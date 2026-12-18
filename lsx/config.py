import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
VN_TZ = timezone(timedelta(hours=7), "Asia/Ho_Chi_Minh")
TS_FMT = "%Y-%m-%d %H:%M:%S"


def load_dotenv(path=None):
    """Nạp biến từ file .env (KEY=VALUE). Biến môi trường đã có sẵn thì giữ nguyên."""
    p = Path(path or ROOT / ".env")
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip().removeprefix("export ").strip(), val.strip().strip('"').strip("'")
        os.environ.setdefault(key, val)


def sheet_id_from(value):
    """Nhận ID hoặc cả link Google Sheet, trả về ID."""
    m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", value or "")
    return m.group(1) if m else (value or "").strip()


def load_config(path=None):
    load_dotenv()
    p = Path(path or os.environ.get("LSX_CONFIG") or ROOT / "config.yaml")
    cfg = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    st = cfg.setdefault("storage", {})
    st["backend"] = os.environ.get("STORAGE") or st.get("backend", "sqlite")
    st["gsheet_id"] = sheet_id_from(os.environ.get("GSHEET_URL") or os.environ.get("GSHEET_ID")
                                    or st.get("gsheet_id", ""))
    st["credentials_file"] = (
        os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
        or st.get("credentials_file", "service_account.json")
    )
    cfg.setdefault("pricing", {}).setdefault("packages", [])
    cfg.setdefault("calculator", {})
    return cfg


def resolve(path):
    p = Path(path)
    return p if p.is_absolute() else ROOT / p


def default_interval_seconds(cfg):
    """Chu kỳ lấy số mặc định (giây): `poll_interval_seconds`, hoặc `poll_interval_minutes` (cách cũ)."""
    if cfg.get("poll_interval_seconds"):
        return int(cfg["poll_interval_seconds"])
    return int(cfg.get("poll_interval_minutes", 1)) * 60


def now_vn():
    """Giờ Việt Nam hiện tại, dạng naive datetime (không kèm tzinfo)."""
    return datetime.now(VN_TZ).replace(tzinfo=None, microsecond=0)


def ms_to_vn(ms):
    return datetime.fromtimestamp(ms / 1000, VN_TZ).replace(tzinfo=None)
