"""Tạo monitor UptimeRobot ping /api/health mỗi 5 phút để Render Free không ngủ.

Cần trong .env:
    UPTIMEROBOT_API_KEY=...   (UptimeRobot -> Integrations & API -> Main API Key)
    APP_URL=https://<tên-service>.onrender.com

Chạy:
    python scripts/setup_uptimerobot.py            # tạo monitor (bỏ qua nếu đã có)
    python scripts/setup_uptimerobot.py --dry-run  # chỉ kiểm tra, không tạo
"""
import argparse
import os
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from lsx.config import load_dotenv  # noqa: E402

API = "https://api.uptimerobot.com/v2"
HEALTH_PATH = "/api/health"
INTERVAL_SECONDS = 300  # 5 phút: mức nhỏ nhất của gói Free, < 15 phút Render cho ngủ
NAME = "LSX 2026 - Render"


def call(method, **params):
    r = requests.post(f"{API}/{method}", data={"api_key": os.environ["UPTIMEROBOT_API_KEY"],
                                                "format": "json", **params}, timeout=30)
    r.raise_for_status()
    body = r.json()
    if body.get("stat") != "ok":
        raise SystemExit(f"UptimeRobot báo lỗi ({method}): {body.get('error')}")
    return body


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    load_dotenv()
    missing = [k for k in ("UPTIMEROBOT_API_KEY", "APP_URL") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"Thiếu {', '.join(missing)} trong .env")
    url = os.environ["APP_URL"].rstrip("/") + HEALTH_PATH

    try:
        r = requests.get(url, timeout=90)  # Render Free có thể mất ~1 phút để thức dậy
        print(f"Kiểm tra {url}: HTTP {r.status_code} {r.text[:20]!r}")
    except requests.RequestException as e:
        print(f"Cảnh báo: chưa truy cập được {url} ({e}). Vẫn có thể tạo monitor.")

    existing = [m for m in call("getMonitors", search=os.environ["APP_URL"]).get("monitors", [])
                if m.get("url") == url]
    if existing:
        m = existing[0]
        print(f"Đã có monitor #{m['id']} '{m['friendly_name']}', chu kỳ {m['interval']} giây. Không tạo thêm.")
        return
    if args.dry_run:
        print(f"[dry-run] Sẽ tạo monitor HTTP '{NAME}' -> {url}, mỗi {INTERVAL_SECONDS} giây.")
        return
    body = call("newMonitor", type=1, url=url, friendly_name=NAME, interval=INTERVAL_SECONDS)
    print(f"Đã tạo monitor #{body['monitor']['id']}: {url}, mỗi {INTERVAL_SECONDS // 60} phút.")


if __name__ == "__main__":
    main()
