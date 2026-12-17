"""Lớp dữ liệu cho web: giữ snapshot trong RAM, tính sẵn thống kê, chạy collector nền.

Dữ liệu chỉ được đọc lại từ kho (SQLite / Google Sheets) khi:
- collector trong cùng tiến trình vừa ghi xong 1 lượt, hoặc
- quá RELOAD_SECONDS (trường hợp collector chạy ở tiến trình khác, vd `python collect.py`).
"""
import io
import json
import logging
import threading
import time
from datetime import datetime

import pandas as pd

from . import money, stats
from .api import VoteApi
from .collector import Collector
from .config import TS_FMT, now_vn
from .storage import make_store

log = logging.getLogger("lsx.service")
RELOAD_SECONDS = 60
ROSTER_CACHE_SECONDS = 300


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
        self.interval = int(cfg.get("poll_interval_minutes", 5))
        self.top_n = int(cfg.get("top_n", 10))
        self._lock = threading.RLock()
        self._store = None
        self.store_error = None
        self.loaded_at = 0.0
        self.stale = True
        self.version = 0
        self.df = stats.prepare(pd.DataFrame())
        self.runs = pd.DataFrame()
        self.meta = {}
        self._cache = {}
        self.collector = None
        self.collector_error = None
        self._api = None
        self._roster = {}  # cat -> (time.time(), ts, rows): danh sách lấy trực tiếp khi chưa có snapshot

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

    def ensure_fresh(self):
        if not self.stale and time.time() - self.loaded_at < RELOAD_SECONDS:
            return
        with self._lock:
            if not self.stale and time.time() - self.loaded_at < RELOAD_SECONDS:
                return
            try:
                s = self.store()
                t = time.time()
                snap, runs, meta = s.load_snapshots(), s.load_runs(), s.get_meta()
                self.df = stats.prepare(snap)
                self.runs, self.meta = runs, meta
                self.version += 1
                self._cache.clear()
                self.store_error = None
                log.info("Nạp dữ liệu: %d dòng trong %.1fs", len(self.df), time.time() - t)
            except Exception as e:
                self.store_error = str(e)
                log.error("Không nạp được dữ liệu: %s", e)
            finally:
                self.loaded_at = time.time()
                self.stale = False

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
                    self.collector = Collector(self.cfg, store, on_collected=self.mark_stale)
                    self.collector_error = None
                    self.collector.run_forever()
                except Exception as e:
                    self.collector_error = str(e)
                    log.error("Collector lỗi, thử lại sau 60 giây: %s", e)
                    time.sleep(60)

        threading.Thread(target=loop, name="collector", daemon=True).start()

    # ------------------------------------------------------------------ thời gian sự kiện
    def event_times(self):
        start = datetime.strptime(self.meta.get("event_start", self.cfg["event_start_fallback"]), TS_FMT)
        end = datetime.strptime(self.meta.get("event_end", self.cfg["event_end_fallback"]), TS_FMT)
        return start, end

    def hours_left(self):
        return max((self.event_times()[1] - now_vn()).total_seconds() / 3600, 0)

    # ------------------------------------------------------------------ tính toán (có cache)
    def _base(self):
        def build():
            iv = stats.intervals(self.df, self.interval)
            return {
                "iv": iv,
                "hourly_c": stats.bucketed(iv, "h", self.interval, True),
                "hourly_cat": stats.bucketed(iv, "h", self.interval, False),
                "daily_c": stats.bucketed(iv, "D", self.interval, True),
                "daily_cat": stats.bucketed(iv, "D", self.interval, False),
            }
        return self._cached("base", build)

    def leaderboard(self, cat, lookback):
        return self._cached(("lb", cat, lookback), lambda: stats.leaderboard(self.df, cat, self.top_n, lookback))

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

    def _cat_data(self, cat, lookback):
        """(bảng xếp hạng, dữ liệu của hạng mục, thời điểm xem trước hoặc None)."""
        d = self.df[self.df["category"] == cat]
        if not d.empty:
            return self.leaderboard(cat, lookback), d, None
        ts, rows = self.live_roster(cat)
        pdf = stats.prepare(pd.DataFrame([{**r, "ts": ts.strftime(TS_FMT), "category": cat} for r in rows]))
        return stats.leaderboard(pdf, cat, self.top_n, lookback), pdf, ts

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
            "top_n": self.top_n, "interval": self.interval,
            "baseline_artist": self.cfg.get("baseline_artist", ""),
            "lookback_default": int(self.cfg["calculator"].get("lookback_hours", 6)),
            "margin_default": int(self.cfg["calculator"].get("safety_margin_percent", 5)),
            "packages": money.normalize_packages(self.cfg["pricing"]["packages"]),
            "footer": self.cfg.get("footer", {}),
            "last_snapshot": None if self.df.empty else self.df["ts"].max().strftime(TS_FMT),
            "store_error": self.store_error,
        }

    # ------------------------------------------------------------------ API: hạng mục
    def category_payload(self, cat, lookback, base_id=None, packages=None):
        try:
            lb, d, preview_ts = self._cat_data(cat, lookback)
        except Exception as e:
            log.warning("Không lấy được danh sách nghệ sĩ %s: %s", cat, e)
            return {"empty": True, "error": str(e)}
        if base_id not in set(lb["candidate_id"]):
            base_id = self.default_base_id(lb)
        hl = self.hours_left()
        cmp, b = stats.compare_to_base(lb, base_id, hl)
        pkgs = packages if packages is not None else self.cfg["pricing"]["packages"]
        g24 = float(lb["tăng 24h"].sum())
        summary = stats.candidate_summary(d, self._base()["hourly_c"], cat)
        rr = money.per_vote_range(pkgs)
        if rr:
            summary["vnd_day_low"] = summary["TB 1 ngày"] * rr[0]
            summary["vnd_day_high"] = summary["TB 1 ngày"] * rr[1]
        pos = int(cmp.index[cmp["is_base"]][0])
        top_col = f"so với mốc Top {self.top_n}"
        return {
            "empty": False,
            "preview": None if preview_ts is None else preview_ts.strftime(TS_FMT),
            "hours_left": hl,
            "metrics": {
                "total": float(lb["votes"].sum()), "gain_1h": float(lb["tăng 1h"].sum()), "gain_24h": g24,
                "window_24h": float(lb["_win24"].max()), "vnd_24h": money.estimate_vnd(g24, pkgs),
            },
            "leaderboard": records(lb.rename(columns={top_col: "top_gap", "cách hạng trên": "gap_above",
                                                      "tăng 1h": "gain_1h", "tăng 24h": "gain_24h", "hạng": "rank_api"})
                                   [["candidate_id", "rank_api", "name", "votes", "gap_above"]
                                    + (["top_gap"] if top_col in lb else []) + ["gain_1h", "gain_24h", "rate_h"]]),
            "base": {
                "candidate_id": base_id, "name": b["name"], "rank": int(b["hạng"]), "votes": float(b["votes"]),
                "position": pos,
                "gap_top1": float(cmp.iloc[0]["chênh lệch"]) if pos > 0 else None,
                "above": None if pos == 0 else {"name": cmp.iloc[pos - 1]["name"], "gap": float(cmp.iloc[pos - 1]["chênh lệch"])},
                "below": None if pos + 1 >= len(cmp) else {"name": cmp.iloc[pos + 1]["name"], "gap": float(-cmp.iloc[pos + 1]["chênh lệch"])},
                "top_gap": float(lb.loc[lb["candidate_id"] == base_id, top_col].iloc[0]) if top_col in lb else None,
            },
            "compare": records(cmp.rename(columns={"hạng": "rank_api", "chênh lệch": "diff", "thay đổi 1h": "diff_change_1h",
                                                   "giờ bắt kịp": "catch_up_h", "kịp trước khi đóng cổng": "in_time",
                                                   "tăng 1h": "gain_1h", "tăng 24h": "gain_24h"})),
            "summary": records(summary.rename(columns={
                "tăng từ khi theo dõi": "gain_total", "số giờ theo dõi": "hours_tracked", "TB 1 giờ": "avg_h",
                "TB 1 ngày": "avg_day", "giờ cao điểm": "peak_hour", "vote giờ cao điểm": "peak_votes"})),
            "vote_price_range": rr,
        }

    def series_payload(self, cat, ids=()):
        base = self._base()
        hc = base["hourly_cat"][base["hourly_cat"]["category"] == cat]
        dc = base["daily_cat"][base["daily_cat"]["category"] == cat]
        out = {
            "hourly": records(hc[["bucket", "delta", "status"]]),
            "daily": records(dc[["bucket", "delta", "status"]]),
            "profile": records(stats.hour_of_day_profile(hc).rename(columns={"giờ": "hour", "TB vote": "avg", "số ngày": "days"})),
            "gaps": records(stats.gap_list(self.df[self.df["category"] == cat], self.interval)
                            .rename(columns={"từ": "from", "đến": "to", "số phút": "minutes"})),
        }
        if ids and not self.df.empty:
            h = base["hourly_c"]
            h = h[(h["category"] == cat) & h["candidate_id"].isin(ids)]
            out["artist_hourly"] = records(h[["candidate_id", "name", "bucket", "delta", "status"]])
            d = self.df[(self.df["category"] == cat) & self.df["candidate_id"].isin(ids)]
            # Tổng vote cuối mỗi giờ (giờ không có snapshot -> trống)
            cum = (d.assign(bucket=d["ts"].dt.floor("h")).sort_values("ts")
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
               "storage": self.cfg["storage"]["backend"], "interval": self.interval}
        if not r.empty:
            r["ts"] = pd.to_datetime(r["ts"])
            ok = r[r["status"] == "ok"]
            out.update(ok=int(len(ok)), errors=int((r["status"] != "ok").sum()),
                       last_run=r["ts"].max().strftime(TS_FMT),
                       last_ok=None if ok.empty else ok["ts"].max().strftime(TS_FMT),
                       recent_errors=records(r[r["status"] != "ok"].sort_values("ts", ascending=False).head(100)))
        out["gaps"] = records(stats.gap_list(self.df, self.interval)
                              .rename(columns={"từ": "from", "đến": "to", "số phút": "minutes"}))
        return out

    def health(self):
        c = self.collector
        return {"status": "ok", "now": now_vn().strftime(TS_FMT),
                "collector": getattr(c, "state", None) or ("lỗi" if self.collector_error else "không chạy"),
                "last_ok": c.last_ok.strftime(TS_FMT) if c and c.last_ok else None,
                "error": self.collector_error or self.store_error}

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

