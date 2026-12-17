#!/usr/bin/env bash
# Khởi động trên Render: collector chạy nền (tự khởi động lại nếu bị dừng) + dashboard Streamlit.
set -u

(
  while true; do
    python collect.py
    echo "[start.sh] collector dừng (mã $?), khởi động lại sau 15 giây"
    sleep 15
  done
) &

exec streamlit run app.py --server.port "${PORT:-8501}" --server.address 0.0.0.0
