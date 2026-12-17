"""
LSX 2026 VOTE MONITOR - Entrypoint
==================================
Chạy web dashboard + collector nền (cùng 1 tiến trình):
  python main.py
Mở http://127.0.0.1:8030

Biến môi trường (hoặc .env): APP_HOST, APP_PORT (Render tự đặt PORT), RUN_COLLECTOR=0 để tắt collector nền.
"""
import os

from lsx.config import load_dotenv

if __name__ == "__main__":
    import uvicorn

    load_dotenv()
    host = os.environ.get("APP_HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
    port = int(os.environ.get("PORT") or os.environ.get("APP_PORT") or 8030)
    uvicorn.run("lsx.web:app", host=host, port=port, log_level="info")
