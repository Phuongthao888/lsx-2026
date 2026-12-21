"""Web dashboard (FastAPI + Jinja2 + JS thuần)."""
import base64
import hmac
import threading
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from . import money
from .collector import setup_logging
from .config import ROOT, load_config
from .service import DataService

log = logging.getLogger("lsx.web")
setup_logging()
cfg = load_config()
svc = DataService(cfg)

APP_NAME = "Theo dõi bình chọn LSX 2026"
STATIC_DIR = ROOT / "static"
ASSET_VERSION = str(int(max(p.stat().st_mtime for p in STATIC_DIR.rglob("*") if p.is_file())))
PASSWORD = os.environ.get("APP_PASSWORD", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
RUN_COLLECTOR = os.environ.get("RUN_COLLECTOR", "1").strip().lower() in ("1", "true", "yes", "on")


@asynccontextmanager
async def lifespan(_app):
    if RUN_COLLECTOR:
        svc.start_collector()
        log.info("Collector chạy nền trong cùng tiến trình web")
    # Nạp dữ liệu ngầm ngay khi khởi động: người xem đầu tiên không phải chờ đọc cả sheet
    threading.Thread(target=svc.ensure_fresh, name="preload", daemon=True).start()
    yield


app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
# Nén gzip dữ liệu gửi xuống trình duyệt (JSON, HTML, JS, CSS) khi lớn hơn 1 KB
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)
templates = Jinja2Templates(directory=str(ROOT / "templates"))
templates.env.globals.update(app_name=APP_NAME, asset=lambda p: f"/static/{p}?v={ASSET_VERSION}")

OPEN_PATHS = ("/api/health", "/health", "/static/", "/favicon.ico")


def _basic_ok(request, password):
    auth = request.headers.get("authorization", "")
    if not auth.lower().startswith("basic "):
        return False
    try:
        _, _, pw = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
        return hmac.compare_digest(pw.encode(), password.encode())
    except Exception:
        return False


@app.middleware("http")
async def password_gate(request: Request, call_next):
    """HTTP Basic (tên đăng nhập tuỳ ý). /admin dùng ADMIN_PASSWORD; phần còn lại dùng APP_PASSWORD (nếu có)."""
    path = request.url.path
    if path.startswith("/admin"):
        if not ADMIN_PASSWORD:
            return Response("Trang quản trị đang tắt: hãy đặt biến môi trường ADMIN_PASSWORD rồi khởi động lại.",
                            status_code=403, media_type="text/plain; charset=utf-8")
        if not _basic_ok(request, ADMIN_PASSWORD):
            return Response("Cần mật khẩu quản trị", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="LSX 2026 Admin", charset="UTF-8"'})
    elif PASSWORD and not path.startswith(OPEN_PATHS) and not _basic_ok(request, PASSWORD):
        return Response("Cần mật khẩu", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="LSX 2026", charset="UTF-8"'})
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"footer": cfg.get("footer", {})})


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.api_route("/api/health", methods=["GET", "HEAD"])
@app.api_route("/health", methods=["GET", "HEAD"])
def health():
    """Dùng cho UptimeRobot (GET hoặc HEAD): nhẹ, không cần mật khẩu, không đọc kho dữ liệu."""
    return svc.health()


@app.get("/api/meta")
def meta():
    svc.ensure_fresh()
    return svc.meta_payload()


def _packages(raw):
    if not raw:
        return None
    import json
    try:
        return money.normalize_packages(json.loads(raw))
    except ValueError:
        return None


@app.get("/api/category/{cat}")
def category(cat: str, lookback: int = Query(6, ge=1, le=72), base: str | None = None,
             packages: str | None = None, win: int | None = Query(None, ge=10, le=7 * 86400),
             limit: int | None = Query(None, ge=0, le=1000)):
    if cat not in cfg["categories"]:
        return JSONResponse({"error": "Không có hạng mục này"}, status_code=404)
    svc.ensure_fresh()
    return svc.category_payload(cat, lookback, base, _packages(packages), win, limit)


@app.get("/api/category/{cat}/series")
def series(cat: str, ids: str = "", bucket: int = Query(3600, ge=10, le=7 * 86400),
           span: int = Query(0, ge=0, le=60 * 86400)):
    if cat not in cfg["categories"]:
        return JSONResponse({"error": "Không có hạng mục này"}, status_code=404)
    svc.ensure_fresh()
    return svc.series_payload(cat, tuple(i for i in ids.split(",") if i), bucket, span)


class CalcIn(BaseModel):
    cat: str
    me: str
    mode: str = "top"
    rival: str | None = None
    lookback: int = 6
    hours_left: float = 0
    include_own: bool = True
    margin: float = 5
    packages: list[dict] = []


@app.post("/api/calc")
def calc(body: CalcIn):
    svc.ensure_fresh()
    return svc.calc_payload(body.cat, body.me, "pass" if body.mode == "pass" else "top", body.rival,
                            body.lookback, body.hours_left, body.include_own, body.margin, body.packages)


@app.get("/api/status")
def status():
    svc.ensure_fresh()
    return svc.status_payload()


@app.post("/api/reload")
def reload_data():
    svc.mark_stale()
    svc.ensure_fresh()
    return {"ok": True, "store_error": svc.store_error}


CSV_NAMES = {"snapshots": "lsx_snapshots.csv", "hourly": "lsx_theo_gio.csv", "daily": "lsx_theo_ngay.csv"}


@app.get("/api/export/{kind}.csv")
def export_csv(kind: str):
    if kind not in CSV_NAMES:
        return JSONResponse({"error": "Không có loại này"}, status_code=404)
    svc.ensure_fresh()
    data = svc.export_frames()[kind].to_csv(index=False).encode("utf-8-sig")
    return Response(data, media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{CSV_NAMES[kind]}"'})


@app.get("/api/export.xlsx")
def export_xlsx(lookback: int = Query(6, ge=1, le=72)):
    svc.ensure_fresh()
    return Response(svc.export_xlsx(lookback),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="lsx_2026.xlsx"'})


# ---------------------------------------------------------------------------- admin
@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    return templates.TemplateResponse(request, "admin.html", {"footer": cfg.get("footer", {})})


@app.get("/admin/api/settings")
def admin_settings():
    svc.ensure_fresh()
    return svc.admin_payload()


class SettingsIn(BaseModel):
    seconds: int | None = None              # chu kỳ lấy dữ liệu
    gain_window_seconds: int | None = None  # mặc định cột "Tăng trong W"
    api_safe_seconds: int | None = None     # ngưỡng an toàn khi gọi 1VOTE (chỉ để cảnh báo)


@app.post("/admin/api/report")
def admin_report():
    """Ghi lại các tab báo cáo ngay (đồng bộ, để admin thấy lỗi nếu có)."""
    svc.ensure_fresh()
    if svc.report is None:
        return JSONResponse({"error": "Tab báo cáo chỉ dùng được khi lưu bằng Google Sheets"}, status_code=400)
    svc.report.signature.clear()
    svc.write_report(wait=True)
    return svc.admin_payload()


@app.post("/admin/api/settings")
def admin_save(body: SettingsIn):
    svc.ensure_fresh()
    try:
        svc.set_interval(body.seconds, body.gain_window_seconds, body.api_safe_seconds)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    except Exception as e:
        return JSONResponse({"error": f"Không lưu được vào kho dữ liệu: {e}"}, status_code=500)
    return svc.admin_payload()
