"""Gọi API công khai của 1VOTE (chỉ đọc, không cần đăng nhập)."""
import logging
import time

import requests

from .config import ms_to_vn

log = logging.getLogger("lsx.api")


class ApiError(Exception):
    pass


class FetchFailed(Exception):
    def __init__(self, attempts, last_error):
        super().__init__(f"Thất bại sau {attempts} lần: {last_error}")
        self.attempts = attempts
        self.last_error = last_error


class VoteApi:
    TRENDS_LIMIT = 500

    def __init__(self, cfg):
        self.base = cfg["api_base"].rstrip("/")
        self.tenant = cfg["tenant_id"]
        http = cfg.get("http", {})
        self.timeout = http.get("timeout_seconds", 20)
        self.backoff = list(http.get("backoff_seconds", [5, 15, 45]))
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": http.get("user_agent", "lsx-vote-monitor/1.0"),
            "Accept": "application/json",
            "Origin": cfg["site_url"],
            "Referer": cfg["site_url"].rstrip("/") + "/",
        })

    def _get(self, path):
        r = self.session.get(self.base + path, timeout=self.timeout)
        r.raise_for_status()
        body = r.json()
        if body.get("errorCode") != 0:
            raise ApiError(f"errorCode={body.get('errorCode')} message={body.get('message')}")
        return body["data"]

    def get_with_retry(self, path):
        attempts, last = 0, None
        for wait in [0] + self.backoff:
            if wait:
                time.sleep(wait)
            attempts += 1
            try:
                return self._get(path), attempts
            except (requests.RequestException, ValueError, KeyError, ApiError) as e:
                last = e
                log.warning("Lỗi lần %d khi gọi %s: %s", attempts, path, e)
        raise FetchFailed(attempts, last)

    def events(self):
        data, _ = self.get_with_retry(f"/v2/tenants/{self.tenant}/events")
        return {
            "start": ms_to_vn(data["startTime"]),
            "end": ms_to_vn(data["endTime"]),
            "ended": bool(data.get("ended")),
            "events": {e["id"]: (e.get("name") or {}).get("vi", e["id"]) for e in data.get("events", [])},
        }

    def vote_trends(self, event_id):
        """Trả về (danh sách {candidate_id, name, votes, rank}, số lần thử)."""
        # Mặc định API chỉ trả 50 người đầu, phải truyền limit để lấy đủ
        path = f"/v2/tenants/{self.tenant}/events/{event_id}/vote-trends?limit={self.TRENDS_LIMIT}"
        data, attempts = self.get_with_retry(path)
        items = data.get("items") or []
        if not items:
            raise FetchFailed(attempts, ApiError("API trả về danh sách rỗng"))
        if len(items) >= self.TRENDS_LIMIT:
            log.warning("[%s] Nhận đúng %d người = giới hạn limit, có thể còn thiếu", event_id, len(items))
        rows = [{
            "candidate_id": str(it["candidateId"]),
            "name": str(it["name"]).strip(),
            "votes": int(it["totalVotes"]),
            "rank": int(it["rank"]),
        } for it in items]
        return rows, attempts
