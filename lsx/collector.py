"""Vòng lặp thu thập: mỗi chu kỳ lưu một snapshot cho từng hạng mục.

Chu kỳ mặc định lấy từ config (`poll_interval_seconds`), có thể đổi lúc đang chạy ở trang /admin
(lưu vào meta `poll_interval_seconds`, collector nhận ngay qua `wake`).
"""
import collections
import logging
import threading
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler

from .api import FetchFailed, VoteApi
from .config import TS_FMT, default_interval_seconds, now_vn, resolve

log = logging.getLogger("lsx.collector")


def setup_logging():
    logs = resolve("logs")
    logs.mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    if not root.handlers:
        fh = RotatingFileHandler(logs / "collector.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
        fh.setFormatter(fmt)
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(fh)
        root.addHandler(sh)


MIN_INTERVAL_SECONDS = 10
MAX_INTERVAL_SECONDS = 3600


def clamp_interval(seconds):
    return int(min(max(int(seconds), MIN_INTERVAL_SECONDS), MAX_INTERVAL_SECONDS))


class Collector:
    def __init__(self, cfg, store, api=None, on_collected=None, interval_provider=None):
        self.cfg = cfg
        # on_collected(saved, runs): gọi sau mỗi lượt; saved = [(ts, cat, rows)], runs = [(ts, cat, status, attempts, error)]
        self.on_collected = on_collected
        self.interval_provider = interval_provider  # hàm trả về số giây; None = đọc meta trong kho
        self.wake = threading.Event()  # set() để collector tính lại chu kỳ ngay
        self.durations = collections.deque(maxlen=20)  # thời gian mỗi lượt (giây)
        self._meta_interval = (0.0, None)
        self.state = "khởi động"
        self.last_ok = None
        self.last_error = None
        self.store = store
        self.api = api or VoteApi(cfg)
        self.default_interval = default_interval_seconds(cfg)
        self.start = datetime.strptime(cfg["event_start_fallback"], TS_FMT)
        self.end = datetime.strptime(cfg["event_end_fallback"], TS_FMT)
        self.pending = []  # snapshot đã lấy được nhưng ghi vào kho bị lỗi -> ghi lại lượt sau

    def refresh_meta(self):
        try:
            ev = self.api.events()
        except FetchFailed as e:
            log.error("Không đọc được thông tin sự kiện: %s", e)
            return
        self.start, self.end = ev["start"], ev["end"]
        meta = {"event_start": ev["start"].strftime(TS_FMT), "event_end": ev["end"].strftime(TS_FMT),
                "ended": ev["ended"], "meta_updated": now_vn().strftime(TS_FMT)}
        meta.update({f"name:{k}": v for k, v in ev["events"].items()})
        try:
            self.store.set_meta(meta)
        except Exception:
            log.exception("Không ghi được meta")
        log.info("Cổng bình chọn: %s -> %s", meta["event_start"], meta["event_end"])

    def save_roster(self):
        """Trước giờ mở cổng: lưu danh sách nghệ sĩ (chưa lưu số vote vì đều = 0)."""
        for cat in self.cfg["categories"]:
            try:
                rows, _ = self.api.vote_trends(cat)
                self.store.save_candidates(cat, rows)
                log.info("[%s] Đã lưu danh sách %d nghệ sĩ", cat, len(rows))
            except Exception as e:
                log.warning("[%s] Chưa lưu được danh sách nghệ sĩ: %s", cat, e)

    def current_interval(self):
        """Chu kỳ hiện tại (giây)."""
        if self.interval_provider:
            return clamp_interval(self.interval_provider())
        checked, val = self._meta_interval
        if time.time() - checked > 60 or self.wake.is_set():
            try:
                val = self.store.get_meta().get("poll_interval_seconds")
            except Exception:
                pass
            self._meta_interval = (time.time(), val)
        return clamp_interval(val or self.default_interval)

    def _flush_pending(self):
        still = []
        for item in self.pending:
            try:
                self.store.save_snapshot(*item)
                self._safe_log_run(item[0], item[1], "ok", 1, "ghi bù sau lỗi lưu trữ")
                self._saved.append(item)
            except Exception as e:
                log.warning("Ghi bù vẫn lỗi: %s", e)
                still.append(item)
        self.pending = still

    def collect_once(self):
        """Lấy 1 lượt cho mọi hạng mục. Trả về (saved, runs) của lượt này."""
        started = time.time()
        self._saved, self._runs = [], []
        self._flush_pending()
        for cat in self.cfg["categories"]:
            ts = now_vn()
            try:
                rows, attempts = self.api.vote_trends(cat)
            except FetchFailed as e:
                log.error("[%s] MẤT DỮ LIỆU lượt %s: %s", cat, ts, e)
                self.last_error = f"{ts:%H:%M %d/%m} {cat}: {e}"
                self._safe_log_run(ts, cat, "error", e.attempts, str(e.last_error)[:300])
                continue
            try:
                self.store.save_snapshot(ts, cat, rows)
                self._safe_log_run(ts, cat, "ok", attempts, "")
                self._saved.append((ts, cat, rows))
                self.last_ok = ts
                log.info("[%s] %s: %d nghệ sĩ, tổng %d vote", cat, ts, len(rows), sum(r["votes"] for r in rows))
            except Exception as e:
                log.exception("[%s] Lỗi ghi lưu trữ, sẽ ghi bù", cat)
                self.last_error = f"{ts:%H:%M %d/%m} {cat}: lỗi ghi lưu trữ: {e}"
                self.pending.append((ts, cat, rows))
        self.durations.append(time.time() - started)
        return self._saved, self._runs

    def _safe_log_run(self, *args):
        if hasattr(self, "_runs"):
            self._runs.append(args)
        try:
            self.store.log_run(*args)
        except Exception:
            log.exception("Không ghi được nhật ký lượt chạy")

    def window_state(self, now):
        if not self.cfg.get("only_during_event", True):
            return "during"
        if now < self.start - timedelta(minutes=10):
            return "before"
        if now > self.end + timedelta(minutes=int(self.cfg.get("grace_minutes_after_end", 60))):
            return "after"
        return "during"

    def _sleep_to_next_slot(self):
        """Ngủ tới mốc tròn của chu kỳ (vd 5 phút: …:00, :05…). Đổi chu kỳ ở /admin sẽ đánh thức ngay."""
        while True:
            interval = self.current_interval()
            wait = interval - (time.time() % interval) + (3 if interval >= 120 else 1)
            self.wake.clear()
            if not self.wake.wait(wait):
                return
            log.info("Chu kỳ thu thập đổi thành %d giây", self.current_interval())

    def run_forever(self):
        last_meta = 0.0
        last_roster = 0.0
        announced = None
        while True:
            if time.time() - last_meta > 3600:
                self.refresh_meta()
                last_meta = time.time()
            state = self.window_state(now_vn())
            self.state = {"before": "chờ mở cổng", "during": "đang thu thập", "after": "đã đóng cổng"}[state]
            if state != announced:
                log.info("Trạng thái: %s", {"before": "chờ mở cổng", "during": "đang thu thập",
                                            "after": "đã đóng cổng, ngừng thu thập"}[state])
                announced = state
            if state == "during":
                saved, runs = self.collect_once()
                if self.on_collected:
                    try:
                        self.on_collected(saved, runs)
                    except Exception:
                        log.exception("on_collected lỗi")
                self._sleep_to_next_slot()
            elif state == "before":
                if time.time() - last_roster > 3600:
                    self.save_roster()
                    last_roster = time.time()
                self._sleep_to_next_slot()
            else:
                time.sleep(3600)
