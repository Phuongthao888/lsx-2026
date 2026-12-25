"""Lớp dữ liệu cho web: giữ snapshot trong RAM, tính sẵn thống kê, chạy collector nền.

Đọc toàn bộ kho (SQLite / Google Sheets) chỉ khi khởi động hoặc bấm "Tải lại".
- Collector chạy trong cùng tiến trình: mỗi lượt mới được THÊM THẲNG vào RAM, không đọc lại kho
  (chu kỳ ngắn mà đọc lại cả sheet mỗi lần sẽ rất chậm và tốn quota).
- Collector chạy tiến trình khác (`python collect.py`): đọc lại kho sau mỗi chu kỳ (tối thiểu 60 giây).
"""
import copy
import ctypes
import io
import json
import logging
import sys
import threading
import time
from datetime import datetime

import pandas as pd

from . import money, stats
from .api import VoteApi
from .collector import MAX_INTERVAL_SECONDS, MIN_INTERVAL_SECONDS, Collector
from .config import TS_FMT, default_interval_seconds, now_vn
from .report import SheetReport
from .storage import load_credentials, make_store

log = logging.getLogger("lsx.service")
RELOAD_SECONDS = 60
ROSTER_CACHE_SECONDS = 300

# Giới hạn Google Sheets API (theo tài liệu Google, có thể thay đổi):
SHEET_CELL_LIMIT = 10_000_000          # ô / file
SHEET_WRITE_PER_MIN = 60               # request ghi / phút / người dùng (service account)
SHEET_READ_PER_MIN = 60                # request đọc / phút / người dùng

# Cột "Tăng trong W giây" và gộp biểu đồ: giới hạn người dùng được chọn
WIN_MIN_SECONDS, WIN_MAX_SECONDS = 10, 7 * 86400
BUCKET_MAX_COUNT = 3000                # số cột tối đa trên 1 biểu đồ


def release_memory():
    """Linux (Render): trả phần RAM pandas vừa giải phóng về hệ điều hành, tránh vượt 512 MB."""
    if _libc is not None:
        try:
            _libc.malloc_trim(0)
        except Exception:
            pass


def _load_libc():
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL("libc.so.6")
        libc.mallopt(-8, 2)  # M_ARENA_MAX = 2: nhiều luồng không tạo thêm vùng nhớ riêng (đỡ phình RAM)
        return libc
    except Exception:
        return None


_libc = _load_libc()


def records(df):
    """DataFrame -> list[dict] an toàn cho JSON (NaN -> null, thời gian -> chuỗi)."""
    if df is None or len(df) == 0:
        return []
    out = df.copy()
    for c in out.columns:
        if pd.api.types.is_datetime64_any_dtype(out[c]):
            out[c] = out[c].dt.strftime(TS_FMT)
    return json.loads(out.to_json(orient="records", force_ascii=False))


class DataService:
    def __init__(self, cfg):
        self.cfg = cfg
        self.default_interval = default_interval_seconds(cfg)
        self.default_gain_window = int(cfg.get("gain_window_seconds", 60))
        self.default_api_safe = int(cfg.get("api_safe_interval_seconds", 60))
        self.inprocess = False  # collector chạy trong tiến trình web?
        self.top_n = int(cfg.get("top_n", 10))
        self._lock = threading.RLock()
        self._store = None
        self.store_error = None
        self.loaded_at = 0.0
        self.stale = True
        self.version = 0
        self.df = stats.prepare(pd.DataFrame())   # dữ liệu ĐANG PHỤC VỤ người xem (đã tính sẵn thống kê)
        self.runs = pd.DataFrame()
        self.meta = {}
        self._cache = {}
        # Dữ liệu mới nhất (có thể chưa tính xong thống kê). Luồng "warm" tính sẵn rồi mới đổi sang phục vụ,
        # nên người xem không bao giờ phải chờ tính lại sau mỗi lượt lấy số.
        self._latest_df = self.df
        self._latest_runs = self.runs
        self._gen = 0                      # tăng khi nạp lại toàn bộ / đổi chu kỳ -> bỏ kết quả đang tính dở
        self._warm_event = threading.Event()
        self._warm_thread = None
        self._new_rows = None              # chỉ dùng trong bản sao lúc tính sẵn: các dòng mới so với bản đang phục vụ
        self._prev_base = None
        self.warm_seconds = None
        self.collector = None
        self.collector_error = None
        self._api = None
        self._roster = {}  # cat -> (time.time(), ts, rows): danh sách lấy trực tiếp khi chưa có snapshot
        self.report = None
        st = cfg["storage"]
        if st["backend"] == "gsheets" and (cfg.get("report") or {}).get("enabled", True) and st.get("gsheet_id"):
            try:
                self.report = SheetReport(cfg, st["gsheet_id"], load_credentials(st["credentials_file"]))
            except Exception as e:
                log.warning("Không bật được tab báo cáo: %s", e)

    # ------------------------------------------------------------------ kho dữ liệu
    def store(self):
        if self._store is None:
            try:
                self._store = make_store(self.cfg)
                self.store_error = None
            except Exception as e:
                self.store_error = str(e)
                raise
        return self._store

    def mark_stale(self):
        self.stale = True

    def _needs_reload(self):
        if self.stale:
            return True
        if self.inprocess:
            return False
        return time.time() - self.loaded_at > max(RELOAD_SECONDS, self.interval_seconds())

    def ensure_fresh(self):
        if not self._needs_reload():
            return
        with self._lock:
            if not self._needs_reload():
                return
            try:
                s = self.store()
                t = time.time()
                if hasattr(s, "load_all"):  # Google Sheets: gộp request cho nhanh
                    snap, runs, meta = s.load_all()
                else:
                    snap, runs, meta = s.load_snapshots(), s.load_runs(), s.get_meta()
                self.df = stats.prepare(snap)
                self.runs, self.meta = runs, meta
                self._latest_df, self._latest_runs = self.df, self.runs
                self._gen += 1
                self.version += 1
                self._cache = {}
                self.store_error = None
                log.info("Nạp dữ liệu: %d dòng trong %.1fs", len(self.df), time.time() - t)
                del snap
                release_memory()
                self._seed_interval()
                self.request_warm()
                if self.inprocess:
                    self.write_report()
            except Exception as e:
                self.store_error = str(e)
                log.error("Không nạp được dữ liệu: %s", e)
            finally:
                self.loaded_at = time.time()
                self.stale = False

    def on_collected(self, saved, runs):
        """Collector trong tiến trình vừa xong 1 lượt: thêm thẳng vào RAM."""
        if self.loaded_at == 0:
            self.stale = True  # chưa nạp lần nào -> lần sau nạp đủ từ kho
            return
        with self._lock:
            new = [{"ts": ts.strftime(TS_FMT), "category": cat, **r} for ts, cat, rows in saved for r in rows]
            if new:
                # Dòng mới luôn mới hơn mọi dòng cũ, nên chỉ nối vào cuối: thứ tự thời gian trong từng nghệ sĩ vẫn đúng
                add = stats.prepare(pd.DataFrame(new))
                self._latest_df = stats.append_rows(self._latest_df, add)
            if runs:
                add = pd.DataFrame([[a.strftime(TS_FMT) if hasattr(a, "strftime") else a, b, c, d, e]
                                    for a, b, c, d, e in runs], columns=["ts", "category", "status", "attempts", "error"])
                self._latest_runs = pd.concat([self._latest_runs, add], ignore_index=True) if len(self._latest_runs) else add
        self.request_warm()
        if saved:
            self.write_report()

    # ------------------------------------------------------------------ tính sẵn thống kê (luồng nền)
    def request_warm(self):
        if self._warm_thread is None or not self._warm_thread.is_alive():
            self._warm_thread = threading.Thread(target=self._warm_loop, name="warm", daemon=True)
            self._warm_thread.start()
        self._warm_event.set()

    def _warm_loop(self):
        while True:
            self._warm_event.wait()
            self._warm_event.clear()
            try:
                self.warm_once()
            except Exception:
                log.exception("Tính sẵn thống kê lỗi")

    def warm_once(self):
        """Tính sẵn thống kê cho bản dữ liệu mới nhất trên một BẢN SAO, xong mới đổi sang phục vụ."""
        t = time.time()
        with self._lock:
            df, runs, gen = self._latest_df, self._latest_runs, self._gen
            pub_df, pub_version = self.df, self.version
            pub_base = self._cache.get((pub_version, "base"))
        shadow = copy.copy(self)
        shadow.df, shadow.runs = df, runs
        shadow._cache = {}
        shadow.version = -1
        # Tính thêm phần mới nếu bản mới = bản đang phục vụ + các dòng nối thêm
        if pub_base is not None and 0 < len(pub_df) <= len(df) and df.iloc[:1].index.equals(pub_df.iloc[:1].index) \
                and gen == pub_base.get("gen"):
            shadow._new_rows = df.iloc[len(pub_df):]
            shadow._prev_base = pub_base
        else:
            shadow._new_rows = shadow._prev_base = None
        shadow._gen_for_base = gen
        shadow.warm_defaults()
        with self._lock:
            if gen != self._gen:        # vừa nạp lại toàn bộ / đổi chu kỳ: bỏ kết quả, tính lại
                self._warm_event.set()
                return
            self.version += 1
            self.df, self.runs = df, runs
            self._cache = {(self.version, k[1]): v for k, v in shadow._cache.items()}
        del shadow, pub_base
        release_memory()
        self.warm_seconds = time.time() - t
        log.debug("Tính sẵn thống kê %.2fs (%d dòng)", self.warm_seconds, len(df))

    def warm_defaults(self):
        """Tính trước những gì dashboard cần với tuỳ chọn mặc định."""
        self._base()
        lookback = int(self.cfg["calculator"].get("lookback_hours", 6))
        for cat in self.cfg["categories"]:
            if (self.df["category"] == cat).any():
                self.leaderboard(cat, lookback, self.gain_window_seconds())
                self.summary(cat)
                self.series_payload(cat, (), 3600, 0)
                self.gaps(cat)
        self.gaps(None)

    def write_report(self, wait=False):
        """Ghi các tab báo cáo (chạy nền, không làm chậm collector)."""
        if self.report is None or self._latest_df.empty:
            return
        args = (self._latest_df, self.top_n, self.cfg["pricing"]["packages"], self.gain_window_seconds())
        if wait:
            self.report.write(*args)
        else:
            self.report.write_async(*args)

    # ------------------------------------------------------------------ chu kỳ thu thập
    def _seed_interval(self):
        """Lần đầu chạy với chu kỳ mặc định mới: ghi mốc vào lịch sử để dữ liệu từ giờ được so với chu kỳ mới
        (dữ liệu cũ hơn mốc này được so với chu kỳ suy ra từ chính dữ liệu, xem `schedule`)."""
        if self.meta.get("interval_history") or self.meta.get("poll_interval_seconds") or not self.inprocess:
            return
        upd = {"poll_interval_seconds": str(self.default_interval),
               "interval_history": json.dumps([[now_vn().strftime(TS_FMT), self.default_interval]])}
        try:
            self.store().set_meta(upd)
            self.meta.update(upd)
        except Exception as e:
            log.warning("Không ghi được chu kỳ mặc định vào meta: %s", e)

    def _inferred_base_interval(self, before):
        """Chu kỳ thực tế (giây) của dữ liệu trước thời điểm `before`, suy ra từ khoảng cách giữa các snapshot."""
        d = self.df if before is None else self.df[self.df["ts"] < before]
        if d.empty:
            return None
        meds = []
        for _, g in d.groupby("category"):
            ts = pd.Series(sorted(g["ts"].unique()))
            diffs = ts.diff().dt.total_seconds().dropna()
            if len(diffs):
                meds.append(float(diffs.median()))
        if not meds:
            return None
        return max(10, int(round(sorted(meds)[len(meds) // 2] / 10.0) * 10))

    def interval_seconds(self):
        v = self.meta.get("poll_interval_seconds")
        try:
            return int(float(v)) if v else self.default_interval
        except ValueError:
            return self.default_interval

    def interval_history(self):
        try:
            return [(datetime.strptime(t, TS_FMT), int(sec)) for t, sec in json.loads(self.meta.get("interval_history", "[]"))]
        except (ValueError, TypeError):
            return []

    def schedule(self):
        def build():
            hist = self.interval_history()
            base = self._inferred_base_interval(hist[0][0] if hist else None) or self.default_interval
            return stats.Schedule(base, hist)
        return self._cached("schedule", build)

    def gain_window_seconds(self):
        """Khoảng mặc định của cột "Tăng trong W" (admin đặt; người xem có thể đổi riêng trên trình duyệt)."""
        v = self.meta.get("gain_window_seconds")
        try:
            return int(float(v)) if v else self.default_gain_window
        except ValueError:
            return self.default_gain_window

    def api_safe_seconds(self):
        """Ngưỡng chu kỳ (giây) được coi là an toàn khi gọi 1VOTE; chỉ dùng để cảnh báo ở /admin."""
        v = self.meta.get("api_safe_interval_seconds")
        try:
            return int(float(v)) if v else self.default_api_safe
        except ValueError:
            return self.default_api_safe

    def set_interval(self, seconds=None, gain_window=None, api_safe=None):
        upd = {}
        if api_safe is not None:
            api_safe = int(api_safe)
            if not MIN_INTERVAL_SECONDS <= api_safe <= MAX_INTERVAL_SECONDS:
                raise ValueError(f"Ngưỡng an toàn phải từ {MIN_INTERVAL_SECONDS} đến {MAX_INTERVAL_SECONDS} giây")
            upd["api_safe_interval_seconds"] = str(api_safe)
        if seconds is not None and int(seconds) != self.interval_seconds():
            seconds = int(seconds)
            if not MIN_INTERVAL_SECONDS <= seconds <= MAX_INTERVAL_SECONDS:
                raise ValueError(f"Chu kỳ phải từ {MIN_INTERVAL_SECONDS} đến {MAX_INTERVAL_SECONDS} giây")
            hist = [[t.strftime(TS_FMT), sec] for t, sec in self.interval_history()]
            hist.append([now_vn().strftime(TS_FMT), seconds])
            upd.update({"poll_interval_seconds": str(seconds), "interval_history": json.dumps(hist[-200:])})
        if gain_window is not None:
            gain_window = int(gain_window)
            if not WIN_MIN_SECONDS <= gain_window <= WIN_MAX_SECONDS:
                raise ValueError(f"Khoảng 'Tăng trong' phải từ {WIN_MIN_SECONDS} giây đến {WIN_MAX_SECONDS // 86400} ngày")
            upd["gain_window_seconds"] = str(gain_window)
        if not upd:
            return
        self.store().set_meta(upd)
        with self._lock:
            self.meta.update(upd)
            self._gen += 1
            self.version += 1
            self._cache.clear()
        self.request_warm()
        if self.collector and "poll_interval_seconds" in upd:
            self.collector.wake.set()
        log.info("Admin đổi cài đặt: %s", {k: v for k, v in upd.items() if k != "interval_history"})

    def _cached(self, key, fn):
        k = (self.version, key)
        if k not in self._cache:
            self._cache[k] = fn()
        return self._cache[k]

    # ------------------------------------------------------------------ collector nền
    def start_collector(self):
        def loop():
            while True:
                try:
                    store = make_store(self.cfg)  # kết nối riêng cho luồng collector
                    self.collector = Collector(self.cfg, store, on_collected=self.on_collected,
                                               interval_provider=self.interval_seconds)
                    self.collector_error = None
                    self.collector.run_forever()
                except Exception as e:
                    self.collector_error = str(e)
                    log.error("Collector lỗi, thử lại sau 60 giây: %s", e)
                    time.sleep(60)

        self.inprocess = True
        threading.Thread(target=loop, name="collector", daemon=True).start()

    # ------------------------------------------------------------------ thời gian sự kiện
    def event_times(self):
        start = datetime.strptime(self.meta.get("event_start", self.cfg["event_start_fallback"]), TS_FMT)
        end = datetime.strptime(self.meta.get("event_end", self.cfg["event_end_fallback"]), TS_FMT)
        return start, end

    def hours_left(self):
        return max((self.event_times()[1] - now_vn()).total_seconds() / 3600, 0)

    # ------------------------------------------------------------------ tính toán (có cache)
    BUCKETS = {"hourly_c": ("h", True), "hourly_cat": ("h", False), "daily_c": ("D", True), "daily_cat": ("D", False)}

    def _base(self):
        def build():
            sched = self.schedule()
            prev, new = getattr(self, "_prev_base", None), getattr(self, "_new_rows", None)
            gen = getattr(self, "_gen_for_base", self._gen)
            if prev is not None and new is not None and len(new) and not prev["iv"].empty:
                return self._base_incremental(prev, new, sched, gen)
            iv = stats.intervals(self.df, sched)
            out = {"iv": iv, "gen": gen,
                   "last_rows": self.df.groupby(["category", "candidate_id"], sort=False, observed=True).tail(1)}
            for key, (freq, byc) in self.BUCKETS.items():
                out[key] = stats.bucketed(iv, freq, byc)
            return out
        return self._cached("base", build)

    def _base_incremental(self, prev, new, sched, gen):
        """Chỉ tính các khoảng mới và các giờ/ngày bị ảnh hưởng; phần cũ giữ nguyên từ lần trước."""
        small = stats.append_rows(prev["last_rows"], new)
        new_iv = stats.intervals(small, sched)
        new_iv = new_iv[new_iv["ts"] >= new["ts"].min()]
        iv = stats.append_rows(prev["iv"], new_iv)
        out = {"iv": iv, "gen": gen,
               "last_rows": small.groupby(["category", "candidate_id"], sort=False, observed=True).tail(1)}
        last_ts = prev["iv"].groupby("category")["ts"].max()
        cats = iv["category"].unique()
        if any(c not in last_ts.index for c in cats):  # hạng mục mới xuất hiện: tính lại toàn bộ cho chắc
            for key, (freq, byc) in self.BUCKETS.items():
                out[key] = stats.bucketed(iv, freq, byc)
            return out
        # Chỉ cần các khoảng từ đầu ngày của lần trước trở đi (đủ cho cả giờ lẫn ngày)
        recent = iv[iv["ts"] >= last_ts.min().floor("D")]
        recent_by_cat = {c: recent[recent["category"] == c] for c in cats}
        for key, (freq, byc) in self.BUCKETS.items():
            old, pieces = prev[key], []
            for cat in cats:
                # Tính lại từ giờ/ngày cuối của lần trước (có thể chưa trọn) trở đi; phần trước đó giữ nguyên
                cut = last_ts[cat].floor(freq)
                i = recent_by_cat[cat]
                pieces += [old[(old["category"] == cat) & (old["bucket"] < cut)], stats.bucketed(i[i["ts"] >= cut], freq, byc)]
            out[key] = pd.concat(pieces, ignore_index=True)
        return out

    def summary(self, cat):
        return self._cached(("summary", cat), lambda: stats.candidate_summary(
            self.df[self.df["category"] == cat], self._base()["hourly_c"], cat))

    def gaps(self, cat=None):
        d = self.df if cat is None else self.df[self.df["category"] == cat]
        return self._cached(("gaps", cat), lambda: stats.gap_list(d, self.schedule()))

    def leaderboard(self, cat, lookback, win=None):
        win = win or self.gain_window_seconds()
        return self._cached(("lb", cat, lookback, win),
                            lambda: stats.leaderboard(self.df, cat, self.top_n, lookback, win))

    def live_roster(self, cat):
        """Danh sách nghệ sĩ + số vote lấy trực tiếp từ API (cache 5 phút), dùng khi kho chưa có snapshot."""
        hit = self._roster.get(cat)
        if hit and time.time() - hit[0] < ROSTER_CACHE_SECONDS:
            return hit[1], hit[2]
        if self._api is None:
            self._api = VoteApi(self.cfg)
            self._api.backoff = [3]  # giao diện: thử lại 1 lần, không chờ lâu
        rows, _ = self._api.vote_trends(cat)
        ts = now_vn()
        self._roster[cat] = (time.time(), ts, rows)
        return ts, rows

    def _cat_data(self, cat, lookback, win=None):
        """(bảng xếp hạng, dữ liệu của hạng mục, thời điểm xem trước hoặc None)."""
        win = win or self.gain_window_seconds()
        d = self.df[self.df["category"] == cat]
        if not d.empty:
            return self.leaderboard(cat, lookback, win), d, None
        ts, rows = self.live_roster(cat)
        pdf = stats.prepare(pd.DataFrame([{**r, "ts": ts.strftime(TS_FMT), "category": cat} for r in rows]))
        return stats.leaderboard(pdf, cat, self.top_n, lookback, win), pdf, ts

    def default_base_id(self, lb):
        want = str(self.cfg.get("baseline_artist", "")).strip().lower()
        hit = lb[lb["name"].str.strip().str.lower() == want]
        return (hit if len(hit) else lb).iloc[0]["candidate_id"]

    # ------------------------------------------------------------------ API: meta
    def meta_payload(self):
        start, end = self.event_times()
        cats = [{"id": k, "label": v, "name": self.meta.get(f"name:{k}", v)} for k, v in self.cfg["categories"].items()]
        return {
            "categories": cats,
            "event_start": start.strftime(TS_FMT), "event_end": end.strftime(TS_FMT),
            "now": now_vn().strftime(TS_FMT),
            "top_n": self.top_n, "interval_seconds": self.interval_seconds(),
            "gain_window_seconds": self.gain_window_seconds(),
            "win_min": WIN_MIN_SECONDS, "win_max": WIN_MAX_SECONDS,
            "baseline_artist": self.cfg.get("baseline_artist", ""),
            "lookback_default": int(self.cfg["calculator"].get("lookback_hours", 6)),
            "margin_default": int(self.cfg["calculator"].get("safety_margin_percent", 5)),
            "packages": money.normalize_packages(self.cfg["pricing"]["packages"]),
            "footer": self.cfg.get("footer", {}),
            "last_snapshot": None if self.df.empty else self.df["ts"].max().strftime(TS_FMT),
            "store_error": self.store_error,
        }

    # ------------------------------------------------------------------ API: hạng mục
    def display_limit(self, cat):
        """Số nghệ sĩ hiện mặc định của hạng mục (0 = hiện đủ)."""
        return int((self.cfg.get("display_limit") or {}).get(cat, 0) or 0)

    def category_payload(self, cat, lookback, base_id=None, packages=None, win=None, limit=None):
        """limit: None = theo config `display_limit`; 0 = hiện đủ. Thống kê luôn tính trên đủ nghệ sĩ,
        chỉ cắt bớt các bảng gửi xuống trình duyệt (luôn giữ nghệ sĩ làm mốc)."""
        win = win or self.gain_window_seconds()
        limit_default = self.display_limit(cat)
        limit = limit_default if limit is None else int(limit)
        try:
            lb, d, preview_ts = self._cat_data(cat, lookback, win)
        except Exception as e:
            log.warning("Không lấy được danh sách nghệ sĩ %s: %s", cat, e)
            return {"empty": True, "error": str(e)}
        if base_id not in set(lb["candidate_id"]):
            base_id = self.default_base_id(lb)
        hl = self.hours_left()
        cmp, b = stats.compare_to_base(lb, base_id, hl)
        pkgs = packages if packages is not None else self.cfg["pricing"]["packages"]
        g24 = float(lb["tăng 24h"].sum())
        summary = (self.summary(cat) if preview_ts is None else stats.candidate_summary(d, self._base()["hourly_c"], cat)).copy()
        rr = money.per_vote_range(pkgs)
        if rr:
            summary["vnd_day_low"] = summary["TB 1 ngày"] * rr[0]
            summary["vnd_day_high"] = summary["TB 1 ngày"] * rr[1]
        pos = int(cmp.index[cmp["is_base"]][0])
        top_col = f"so với mốc Top {self.top_n}"
        actual = lb["_win_s"].dropna()
        total_count = len(lb)
        if 0 < limit < total_count:
            keep = set(lb["candidate_id"].iloc[:limit]) | {base_id}
            lb_out = lb[lb["candidate_id"].isin(keep)]
            cmp_out = cmp[cmp["candidate_id"].isin(keep)]
            summary = summary[summary["candidate_id"].isin(keep)]
        else:
            lb_out, cmp_out = lb, cmp
        return {
            "roster": records(lb.rename(columns={"hạng": "rank_api"})[["candidate_id", "rank_api", "name"]]),
            "total_count": total_count, "shown_count": len(lb_out),
            "limit": limit if 0 < limit < total_count else 0, "limit_default": limit_default,
            "empty": False,
            "preview": None if preview_ts is None else preview_ts.strftime(TS_FMT),
            "gain_window": {"requested": win, "actual": float(actual.median()) if len(actual) else None},
            "hours_left": hl,
            "metrics": {
                "total": float(lb["votes"].sum()), "gain_1h": float(lb["tăng 1h"].sum()), "gain_24h": g24,
                "window_24h": float(lb["_win24"].max()), "vnd_24h": money.estimate_vnd(g24, pkgs),
            },
            "leaderboard": records(lb_out.rename(columns={top_col: "top_gap", "cách hạng trên": "gap_above",
                                                      "tăng 1h": "gain_1h", "tăng 24h": "gain_24h", "hạng": "rank_api",
                                                      "tăng W": "gain_w", "_win_s": "win_s"})
                                   [["candidate_id", "rank_api", "name", "votes", "gap_above"]
                                    + (["top_gap"] if top_col in lb_out else []) + ["gain_1h", "gain_24h", "rate_h", "gain_w", "win_s", "rate_s"]]),
            "base": {
                "candidate_id": base_id, "name": b["name"], "rank": int(b["hạng"]), "votes": float(b["votes"]),
                "position": pos,
                "gap_top1": float(cmp.iloc[0]["chênh lệch"]) if pos > 0 else None,
                "above": None if pos == 0 else {"name": cmp.iloc[pos - 1]["name"], "gap": float(cmp.iloc[pos - 1]["chênh lệch"])},
                "below": None if pos + 1 >= len(cmp) else {"name": cmp.iloc[pos + 1]["name"], "gap": float(-cmp.iloc[pos + 1]["chênh lệch"])},
                "top_gap": float(lb.loc[lb["candidate_id"] == base_id, top_col].iloc[0]) if top_col in lb else None,
            },
            "compare": records(cmp_out.rename(columns={"hạng": "rank_api", "chênh lệch": "diff", "thay đổi 1h": "diff_change_1h",
                                                   "giờ bắt kịp": "catch_up_h", "kịp trước khi đóng cổng": "in_time",
                                                   "tăng 1h": "gain_1h", "tăng 24h": "gain_24h",
                                                   "tăng W": "gain_w", "_win_s": "win_s"})),
            "summary": records(summary.rename(columns={
                "tăng từ khi theo dõi": "gain_total", "số giờ theo dõi": "hours_tracked", "TB 1 giờ": "avg_h",
                "TB 1 ngày": "avg_day", "giờ cao điểm": "peak_hour", "vote giờ cao điểm": "peak_votes"})),
            "vote_price_range": rr,
        }

    def series_payload(self, cat, ids=(), bucket=3600, span=0):
        """bucket: gộp mỗi bao nhiêu giây (>= chu kỳ thu thập); span: chỉ xem `span` giây gần nhất (0 = toàn bộ)."""
        base = self._base()
        hc = base["hourly_cat"][base["hourly_cat"]["category"] == cat]
        dc = base["daily_cat"][base["daily_cat"]["category"] == cat]
        bucket = int(bucket)
        floor_s = self.interval_seconds()
        clamped = bucket < floor_s
        bucket = max(bucket, floor_s)
        iv = base["iv"][base["iv"]["category"] == cat]
        d_cat = self.df[self.df["category"] == cat]
        start = None
        if span and not d_cat.empty:
            start = d_cat["ts"].max() - pd.Timedelta(seconds=int(span))
            iv = iv[iv["ts"] > start]
            d_cat = d_cat[d_cat["ts"] >= start]
        n_buckets = 0 if iv.empty else (iv["ts"].max() - iv["ts"].min()).total_seconds() / bucket
        if n_buckets > BUCKET_MAX_COUNT:
            return {"error": f"Quá nhiều cột ({int(n_buckets):,}). Hãy gộp theo khoảng dài hơn hoặc xem khoảng thời gian ngắn hơn."
                    .replace(",", "."), "bucket_seconds": bucket}
        if bucket == 3600 and not span:  # mặc định: dùng lại bảng theo giờ đã tính sẵn
            bc = hc
        else:
            bc = self._cached(("bucket_cat", cat, bucket, span), lambda: stats.bucketed(iv, bucket, False))
        out = {
            "bucket_seconds": bucket, "bucket_clamped": clamped, "span_seconds": int(span or 0),
            "buckets": records(bc[["bucket", "delta", "status"]]),
            "hourly": records(hc[["bucket", "delta", "status"]]),
            "daily": records(dc[["bucket", "delta", "status"]]),
            "profile": records(stats.hour_of_day_profile(hc).rename(columns={"giờ": "hour", "TB vote": "avg", "số ngày": "days"})),
            "gaps": records(self.gaps(cat).rename(columns={"từ": "from", "đến": "to", "số phút": "minutes"})),
        }
        if ids and not d_cat.empty:
            h = stats.bucketed(iv[iv["candidate_id"].isin(ids)], bucket, True)
            out["artist_hourly"] = records(h[["candidate_id", "name", "bucket", "delta", "status"]])
            d = d_cat[d_cat["candidate_id"].isin(ids)]
            # Tổng vote cuối mỗi khoảng (khoảng không có snapshot -> trống)
            cum = (d.assign(bucket=d["ts"].dt.floor(f"{bucket}s")).sort_values("ts")
                   .groupby(["candidate_id", "name", "bucket"])["votes"].last().reset_index())
            out["artist_total"] = records(cum)
        return out

    def calc_payload(self, cat, me_id, mode, rival_id, lookback, hours_left, include_own, margin, packages):
        lb, _, _ = self._cat_data(cat, lookback)
        res = money.plan_target(lb, me_id, mode, rival_id, self.top_n, hours_left, include_own, margin)
        res["combo_safe"] = money.cheapest_combo(packages, res["need_safe"])
        res["combo_now"] = money.cheapest_combo(packages, res["need_now"])
        return res

    # ------------------------------------------------------------------ API: tình trạng
    def status_payload(self):
        r = self.runs.copy()
        out = {"ok": 0, "errors": 0, "last_run": None, "last_ok": None, "recent_errors": [],
               "store_error": self.store_error, "collector_error": self.collector_error,
               "collector_state": getattr(self.collector, "state", None),
               "collector_last_error": getattr(self.collector, "last_error", None),
               "storage": self.cfg["storage"]["backend"], "interval_seconds": self.interval_seconds()}
        if not r.empty:
            r["ts"] = pd.to_datetime(r["ts"])
            ok = r[r["status"] == "ok"]
            out.update(ok=int(len(ok)), errors=int((r["status"] != "ok").sum()),
                       last_run=r["ts"].max().strftime(TS_FMT),
                       last_ok=None if ok.empty else ok["ts"].max().strftime(TS_FMT),
                       recent_errors=records(r[r["status"] != "ok"].sort_values("ts", ascending=False).head(100)))
        out["gaps"] = records(self.gaps(None).rename(columns={"từ": "from", "đến": "to", "số phút": "minutes"}))
        return out

    def health(self):
        c = self.collector
        return {"status": "ok", "now": now_vn().strftime(TS_FMT),
                "collector": getattr(c, "state", None) or ("lỗi" if self.collector_error else "không chạy"),
                "last_ok": c.last_ok.strftime(TS_FMT) if c and c.last_ok else None,
                "error": self.collector_error or self.store_error}

    # ------------------------------------------------------------------ API: admin
    def admin_payload(self):
        """Số liệu để trang /admin ước tính tác động của chu kỳ (tính phía trình duyệt khi gõ)."""
        cats = list(self.cfg["categories"])
        n_cands = {}
        for c in cats:
            d = self.df[self.df["category"] == c]
            if len(d):
                n_cands[c] = int(d["candidate_id"].nunique())
            else:
                try:
                    n_cands[c] = len(self.live_roster(c)[1])
                except Exception:
                    n_cands[c] = 100
        runs_per_cat = {c: int(self.df.loc[self.df["category"] == c, "ts"].nunique()) for c in cats}
        sheets = self.cfg["storage"]["backend"] == "gsheets"
        # Mỗi lượt / hạng mục: 1 dòng votes + 1 dòng rank (mỗi dòng = số nghệ sĩ + 1 ô) + 1 dòng runs (5 ô)
        cells_per_run = sum(2 * (n_cands[c] + 1) + 5 for c in cats)
        cells_now = (sum(2 * (n_cands[c] + 1) * runs_per_cat[c] for c in cats) + 5 * len(self.runs)
                     + 3 * sum(n_cands.values()) + 50)
        start, end = self.event_times()
        now = now_vn()
        remaining_h = max((end - max(now, start)).total_seconds() / 3600, 0)
        c = self.collector
        durs = sorted(c.durations) if c and c.durations else []
        return {
            "interval_seconds": self.interval_seconds(),
            "default_seconds": self.default_interval,
            "gain_window_seconds": self.gain_window_seconds(),
            "gain_window_default": self.default_gain_window,
            "api_safe_seconds": self.api_safe_seconds(),
            "api_safe_default": self.default_api_safe,
            "win_min": WIN_MIN_SECONDS, "win_max": WIN_MAX_SECONDS,
            "history": [[t.strftime(TS_FMT), sec] for t, sec in self.interval_history()],
            "min_seconds": MIN_INTERVAL_SECONDS, "max_seconds": MAX_INTERVAL_SECONDS,
            "storage": self.cfg["storage"]["backend"], "sheets": sheets,
            "categories": len(cats), "candidates": sum(n_cands.values()),
            "cells_per_run": cells_per_run, "cells_now": cells_now, "cell_limit": SHEET_CELL_LIMIT,
            "writes_per_run": 3 * len(cats), "write_quota_per_min": SHEET_WRITE_PER_MIN,
            "read_quota_per_min": SHEET_READ_PER_MIN,
            "api_requests_per_run": len(cats),
            "remaining_hours": remaining_h,
            "rows_in_memory": int(len(self.df)),
            "run_seconds_median": durs[len(durs) // 2] if durs else None,
            "run_seconds_max": durs[-1] if durs else None,
            "collector_inprocess": self.inprocess,
            "report": None if self.report is None else {
                "sheets": list(self.report.titles.values()), "last_written": self.report.last_written,
                "error": self.report.last_error},
            "event_start": start.strftime(TS_FMT), "event_end": end.strftime(TS_FMT),
        }

    # ------------------------------------------------------------------ xuất file
    def export_frames(self):
        base = self._base()
        names = self.cfg["categories"]
        return {
            "snapshots": self.df.assign(hang_muc=self.df["category"].map(names)),
            "hourly": base["hourly_c"].assign(hang_muc=base["hourly_c"]["category"].map(names)),
            "daily": base["daily_c"].assign(hang_muc=base["daily_c"]["category"].map(names)),
        }

    def export_xlsx(self, lookback):
        frames = self.export_frames()
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            for k in self.cfg["categories"]:
                lb = self.leaderboard(k, lookback)
                if len(lb):
                    lb.drop(columns=[c for c in lb if c.startswith("_")]).to_excel(xw, sheet_name=f"BXH_{k}"[:31], index=False)
            frames["hourly"].to_excel(xw, sheet_name="Theo giờ", index=False)
            frames["daily"].to_excel(xw, sheet_name="Theo ngày", index=False)
            self.runs.to_excel(xw, sheet_name="Nhật ký thu thập", index=False)
            if len(frames["snapshots"]) < 1_000_000:
                frames["snapshots"].to_excel(xw, sheet_name="Snapshot", index=False)
        return buf.getvalue()

