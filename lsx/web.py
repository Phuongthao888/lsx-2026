"""Web dashboard (FastAPI + Jinja2 + JS thuần)."""
import base64
import hmac
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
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
RUN_COLLECTOR = os.environ.get("RUN_COLLECTOR", "1").strip().lower() in ("1", "true", "yes", "on")


@asynccontextmanager
async def lifespan(_app):
    if RUN_COLLECTOR:
        svc.start_collector()
        log.info("Collector chạy nền trong cùng tiến trình web")
    yield


app = FastAPI(title=APP_NAME, docs_url=None, redoc_url=None, lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(ROOT / "templates"))
templates.env.globals.update(app_name=APP_NAME, asset=lambda p: f"/static/{p}?v={ASSET_VERSION}")

OPEN_PATHS = ("/api/health", "/static/", "/favicon.ico")


@app.middleware("http")
async def password_gate(request: Request, call_next):
    """APP_PASSWORD có giá trị => yêu cầu đăng nhập (HTTP Basic, tên đăng nhập tuỳ ý)."""
    if PASSWORD and not request.url.path.startswith(OPEN_PATHS):
        ok = False
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("basic "):
            try:
                _, _, pw = base64.b64decode(auth[6:]).decode("utf-8").partition(":")
                ok = hmac.compare_digest(pw, PASSWORD)
            except Exception:
                ok = False
        if not ok:
            return Response("Cần mật khẩu", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="LSX 2026", charset="UTF-8"'})
    return await call_next(request)


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    return templates.TemplateResponse(request, "index.html", {"footer": cfg.get("footer", {})})


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


@app.get("/api/health")
def health():
    """Dùng cho UptimeRobot: nhẹ, không cần mật khẩu, không đọc kho dữ liệu."""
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
             packages: str | None = None):
    if cat not in cfg["categories"]:
        return JSONResponse({"error": "Không có hạng mục này"}, status_code=404)
    svc.ensure_fresh()
    return svc.category_payload(cat, lookback, base, _packages(packages))


@app.get("/api/category/{cat}/series")
def series(cat: str, ids: str = ""):
    if cat not in cfg["categories"]:
        return JSONResponse({"error": "Không có hạng mục này"}, status_code=404)
    svc.ensure_fresh()
    return svc.series_payload(cat, tuple(i for i in ids.split(",") if i))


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
