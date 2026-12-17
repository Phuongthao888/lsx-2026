"""Chạy collector.

    python collect.py          # chạy liên tục, mỗi 5 phút một snapshot (trong giờ mở cổng)
    python collect.py --once   # lấy 1 snapshot ngay rồi thoát (để thử)
"""
import argparse

from lsx.collector import Collector, setup_logging
from lsx.config import load_config
from lsx.storage import make_store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="lấy 1 snapshot rồi thoát")
    ap.add_argument("--config", help="đường dẫn config.yaml")
    args = ap.parse_args()

    setup_logging()
    cfg = load_config(args.config)
    col = Collector(cfg, make_store(cfg))
    if args.once:
        col.refresh_meta()
        col.collect_once()
    else:
        col.run_forever()


if __name__ == "__main__":
    main()
