"""Tab báo cáo trên Google Sheets cho người làm data: mỗi hạng mục 1 tab, dùng TÊN nghệ sĩ.

- Chỉ GHI vào các tab báo cáo (mặc định "Báo cáo Nữ", "Báo cáo Nam"). App không bao giờ đọc lại các tab này,
  nên sửa/xoá chúng không ảnh hưởng tới dữ liệu gốc (votes_*, rank_*, candidates, runs, meta).
- Mỗi tab gồm: bảng xếp hạng hiện tại + dòng TỔNG CỘNG + giá trị tiền ước tính, biểu đồ cột tổng vote,
  bảng tổng vote theo giờ (mỗi nghệ sĩ 1 cột) và biểu đồ đường Top 10 theo thời gian.
- Mỗi lần cập nhật chỉ tốn 1 request ghi (cả 2 tab). Biểu đồ/định dạng chỉ dựng lại khi cấu trúc đổi
  (thêm nghệ sĩ, thêm 1 giờ lịch sử), tức khoảng 1 lần / giờ.
"""
import logging
import threading
import time

import pandas as pd

from . import money, stats
from .config import TS_FMT, now_vn

log = logging.getLogger("lsx.report")

SUMMARY_HEAD_ROW = 4          # dòng tiêu đề bảng xếp hạng (1-based)
CHART_COL = 11                # biểu đồ đặt từ cột L (0-based 11)
TOP_LINES = 10                # số nghệ sĩ trên biểu đồ đường
DEFAULT_TITLES = {"EVENT_jufqd": "Báo cáo Nữ", "EVENT_WigVk": "Báo cáo Nam"}


def report_titles(cfg):
    titles = dict(DEFAULT_TITLES)
    titles.update((cfg.get("report") or {}).get("sheets") or {})
    return {cat: titles.get(cat, f"Báo cáo {label}") for cat, label in cfg["categories"].items()}


def _num(x):
    return "" if x is None or pd.isna(x) else (int(x) if float(x).is_integer() else round(float(x), 2))


def build_tables(df, cat, label, top_n, packages, gain_s=60):
    """Trả về dict: rows (list các dòng ghi vào sheet), n (số nghệ sĩ), hist_start, hist_rows, hist_cols."""
    d = df[df["category"] == cat]
    if d.empty:
        return None
    lb = stats.leaderboard(d, cat, top_n, 6, gain_s)
    rr = money.per_vote_range(packages)
    price = rr[0] if rr else None
    total = float(lb["votes"].sum())
    dur = lambda s: f"{s} giây" if s < 60 else f"{s // 60} phút" if s < 3600 else f"{s // 3600} giờ"
    gain_txt = dur(gain_s)
    actual = lb["_win_s"].dropna().median() if "_win_s" in lb else None
    if actual is not None and not pd.isna(actual) and actual > gain_s * 1.1:
        gain_txt = f"~{dur(int(round(actual)))} (chu kỳ lấy số)"  # dữ liệu thưa hơn khoảng đã chọn

    head = ["Hạng", "Nghệ sĩ", "Tổng vote", "% hạng mục", f"Tăng {gain_txt}", "Tăng 1 giờ", "Tăng 24 giờ",
            "Giá trị ước tính (VND)", "Giá trị tăng 24 giờ (VND)"]
    rows = [
        [f"{label}: số liệu bình chọn"],
        [f"Cập nhật lúc {now_vn().strftime('%H:%M:%S %d/%m/%Y')} (giờ Việt Nam) · snapshot mới nhất "
         f"{d['ts'].max().strftime('%H:%M:%S %d/%m')} · tab chỉ để xem, hệ thống tự ghi đè mỗi lượt cập nhật"],
        [f"Giá trị tiền = số vote × {price:,.0f} đ/vote (gói rẻ nhất). Là GIÁ TRỊ ƯỚC TÍNH: có vote miễn phí nên số thật có thể thấp hơn."
         .replace(",", ".") if price else "Chưa có bảng giá gói vote trong config.yaml nên chưa quy ra tiền."],
        head,
    ]
    for _, r in lb.iterrows():
        rows.append([
            _num(r["hạng"]), r["name"], _num(r["votes"]),
            round(r["votes"] / total, 4) if total else "",
            _num(r["tăng W"]), _num(r["tăng 1h"]), _num(r["tăng 24h"]),
            _num(r["votes"] * price) if price else "", _num(r["tăng 24h"] * price) if price else "",
        ])
    n = len(lb)
    sums = [lb["tăng W"].sum(), lb["tăng 1h"].sum(), lb["tăng 24h"].sum()]
    rows.append(["", "TỔNG CỘNG", _num(total), 1 if total else "", *(_num(x) for x in sums),
                 _num(total * price) if price else "", _num(sums[2] * price) if price else ""])

    # Tổng vote theo giờ: mỗi giờ lấy snapshot cuối cùng; cột = nghệ sĩ theo thứ hạng hiện tại
    order = list(lb["candidate_id"])
    names = dict(zip(lb["candidate_id"], lb["name"]))
    h = d.assign(bucket=d["ts"].dt.floor("h")).sort_values("ts").groupby(["bucket", "candidate_id"])["votes"].last()
    wide = h.unstack("candidate_id").reindex(columns=order).sort_index()
    hist_start = len(rows) + 3  # 1-based: dòng tiêu đề mục lịch sử
    rows += [[], [],
             ["Tổng vote theo giờ (giá trị tại lần lấy số cuối cùng của mỗi giờ; giờ không có dữ liệu để trống)"],
             ["Giờ", "Tổng hạng mục", *[names[c] for c in order]]]
    for b, line in wide.iterrows():
        vals = [_num(v) for v in line.tolist()]
        s = line.sum(min_count=1)
        rows.append([b.strftime("%d/%m %H:00"), _num(s), *vals])
    return {"rows": rows, "n": n, "summary_cols": len(head), "hist_head": hist_start + 1,
            "hist_rows": len(wide), "hist_cols": 2 + n}


class SheetReport:
    """Ghi các tab báo cáo. Dùng kết nối gspread riêng, không dùng chung với kho dữ liệu."""

    def __init__(self, cfg, sheet_id, credentials_info):
        self.cfg = cfg
        self.sheet_id = sheet_id
        self.creds = credentials_info
        self.titles = report_titles(cfg)
        self.sh = None
        self.sheet_ids = {}
        self.signature = {}        # cat -> (n, hist_rows): đổi thì dựng lại biểu đồ + định dạng
        self.charts_cleaned = False
        self.last_written = None
        self.last_error = None
        self._lock = threading.Lock()
        self._last_run = 0.0

    def _open(self):
        if self.sh is None:
            import gspread
            self.sh = gspread.service_account_from_dict(self.creds).open_by_key(self.sheet_id)
        existing = {ws.title: ws for ws in self.sh.worksheets()}
        for cat, title in self.titles.items():
            ws = existing.get(title) or self.sh.add_worksheet(title=title, rows=200, cols=30)
            self.sheet_ids[cat] = ws.id

    def _remove_old_charts(self):
        """Lần đầu sau khi khởi động: xoá biểu đồ cũ trên các tab báo cáo (để dựng lại, không bị trùng)."""
        meta = self.sh.fetch_sheet_metadata({"fields": "sheets(properties(sheetId),charts(chartId))"})
        mine = set(self.sheet_ids.values())
        reqs = [{"deleteEmbeddedObject": {"objectId": c["chartId"]}}
                for s in meta.get("sheets", []) if s["properties"]["sheetId"] in mine for c in s.get("charts", [])]
        if reqs:
            self.sh.batch_update({"requests": reqs})
        self.charts_cleaned = True

    def _structure_requests(self, cat, t, chart_ids):
        sid = self.sheet_ids[cat]
        n, hh, hr, hc = t["n"], t["hist_head"], t["hist_rows"], t["hist_cols"]
        need_rows = hh + hr + 200
        need_cols = max(hc, CHART_COL + 14)
        rng = lambda r0, r1, c0, c1: {"sheetId": sid, "startRowIndex": r0, "endRowIndex": r1,
                                      "startColumnIndex": c0, "endColumnIndex": c1}
        num_fmt = lambda r0, r1, c0, c1, pattern, typ="NUMBER": {"repeatCell": {
            "range": rng(r0, r1, c0, c1),
            "cell": {"userEnteredFormat": {"numberFormat": {"type": typ, "pattern": pattern}}},
            "fields": "userEnteredFormat.numberFormat"}}
        bold = lambda r0, r1, c0, c1, bg=None: {"repeatCell": {
            "range": rng(r0, r1, c0, c1),
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True},
                                           **({"backgroundColor": bg} if bg else {})}},
            "fields": "userEnteredFormat.textFormat.bold" + (",userEnteredFormat.backgroundColor" if bg else "")}}
        head0 = SUMMARY_HEAD_ROW - 1                  # 0-based dòng tiêu đề bảng xếp hạng
        total0 = head0 + 1 + n                        # 0-based dòng tổng cộng
        grey = {"red": 0.91, "green": 0.94, "blue": 0.98}
        reqs = [
            {"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {
                "rowCount": need_rows, "columnCount": need_cols, "frozenRowCount": 0}},
                "fields": "gridProperties(rowCount,columnCount,frozenRowCount)"}},
            {"repeatCell": {"range": rng(0, need_rows, 0, need_cols), "cell": {"userEnteredFormat": {}},
                            "fields": "userEnteredFormat"}},
            {"repeatCell": {"range": rng(0, 1, 0, 1), "cell": {"userEnteredFormat": {"textFormat": {"bold": True, "fontSize": 14}}},
                            "fields": "userEnteredFormat.textFormat"}},
            bold(head0, head0 + 1, 0, t["summary_cols"], grey),
            bold(total0, total0 + 1, 0, t["summary_cols"], grey),
            num_fmt(head0 + 1, total0 + 1, 2, 3, "#,##0"),
            num_fmt(head0 + 1, total0 + 1, 3, 4, "0.00%", "PERCENT"),
            num_fmt(head0 + 1, total0 + 1, 4, 7, "+#,##0;-#,##0;0"),
            num_fmt(head0 + 1, total0 + 1, 7, 9, "#,##0 \"đ\""),
            bold(hh - 2, hh - 1, 0, 1),
            bold(hh - 1, hh, 0, hc, grey),
            num_fmt(hh, hh + hr, 1, hc, "#,##0"),
            {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 1, "endIndex": 2},
                                           "properties": {"pixelSize": 170}, "fields": "pixelSize"}},
            {"updateDimensionProperties": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": 2, "endIndex": 9},
                                           "properties": {"pixelSize": 120}, "fields": "pixelSize"}},
        ]
        reqs += [{"deleteEmbeddedObject": {"objectId": cid}} for cid in chart_ids]
        src = lambda r0, r1, c0, c1: {"sourceRange": {"sources": [rng(r0, r1, c0, c1)]}}
        bar_h = max(420, 18 * n + 120)
        reqs.append({"addChart": {"chart": {
            "spec": {"title": "Tổng vote hiện tại", "basicChart": {
                "chartType": "BAR", "legendPosition": "NO_LEGEND", "headerCount": 1,
                "axis": [{"position": "BOTTOM_AXIS", "title": "Tổng vote"}],
                "domains": [{"domain": src(head0, total0, 1, 2)}],
                "series": [{"series": src(head0, total0, 2, 3), "targetAxis": "BOTTOM_AXIS",
                            "color": {"red": 0.15, "green": 0.39, "blue": 0.92}}]}},
            "position": {"overlayPosition": {"anchorCell": {"sheetId": sid, "rowIndex": 0, "columnIndex": CHART_COL},
                                             "widthPixels": 720, "heightPixels": bar_h}}}}})
        if hr >= 1:
            k = min(TOP_LINES, n)
            reqs.append({"addChart": {"chart": {
                "spec": {"title": f"Top {k}: tổng vote theo giờ", "basicChart": {
                    "chartType": "LINE", "legendPosition": "RIGHT_LEGEND", "headerCount": 1,
                    "axis": [{"position": "BOTTOM_AXIS", "title": "Giờ"}, {"position": "LEFT_AXIS", "title": "Tổng vote"}],
                    "domains": [{"domain": src(hh - 1, hh + hr, 0, 1)}],
                    "series": [{"series": src(hh - 1, hh + hr, 2 + i, 3 + i), "targetAxis": "LEFT_AXIS"} for i in range(k)]}},
                "position": {"overlayPosition": {"anchorCell": {"sheetId": sid, "rowIndex": bar_h // 21 + 2, "columnIndex": CHART_COL},
                                                 "widthPixels": 720, "heightPixels": 420}}}}})
        return reqs

    def write(self, df, top_n, packages, gain_s):
        if df.empty:
            return
        if not self._lock.acquire(blocking=False):
            return  # lượt trước chưa xong
        try:
            if self.sh is None or not self.sheet_ids:
                self._open()
            if not self.charts_cleaned:
                self._remove_old_charts()
            data, struct = [], []
            for cat, title in self.titles.items():
                t = build_tables(df, cat, self.cfg["categories"][cat], top_n, packages, gain_s)
                if t is None:
                    continue
                sig = (t["n"], t["hist_rows"])
                if self.signature.get(cat) != sig:
                    struct.append((cat, title, t))
                data.append({"range": f"'{title}'!A1", "values": t["rows"]})
            if struct:
                meta = self.sh.fetch_sheet_metadata({"fields": "sheets(properties(sheetId),charts(chartId))"})
                charts = {s["properties"]["sheetId"]: [c["chartId"] for c in s.get("charts", [])] for s in meta["sheets"]}
                reqs = []
                for cat, title, t in struct:
                    if self.signature.get(cat) is None or self.signature[cat][0] != t["n"]:
                        reqs.append({"updateCells": {"range": {"sheetId": self.sheet_ids[cat]}, "fields": "userEnteredValue"}})
                    reqs += self._structure_requests(cat, t, charts.get(self.sheet_ids[cat], []))
                self.sh.batch_update({"requests": reqs})
            if data:
                self.sh.values_batch_update({"valueInputOption": "RAW", "data": data})
            for cat, _, t in struct:
                self.signature[cat] = (t["n"], t["hist_rows"])
            self.last_written = now_vn().strftime(TS_FMT)
            self.last_error = None
        except Exception as e:
            self.last_error = str(e)
            self.signature.clear()  # lần sau dựng lại cho chắc
            log.warning("Không ghi được tab báo cáo: %s", e)
        finally:
            self._last_run = time.time()
            self._lock.release()

    def write_async(self, *args):
        threading.Thread(target=self.write, args=args, name="report", daemon=True).start()
