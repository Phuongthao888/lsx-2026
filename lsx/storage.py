"""Lưu snapshot: SQLite (local) hoặc Google Sheets (Render).

Cả hai backend có cùng giao diện:
  save_snapshot(ts, category, rows)    rows = [{candidate_id, name, votes, rank}]
  log_run(ts, category, status, attempts, error)
  load_snapshots() -> DataFrame[ts, category, candidate_id, name, votes, rank]
  load_runs()      -> DataFrame[ts, category, status, attempts, error]
  set_meta(dict) / get_meta() -> dict
"""
import json
import logging
import os
import sqlite3

import pandas as pd

from .config import TS_FMT, resolve

log = logging.getLogger("lsx.storage")

SNAP_COLS = ["ts", "category", "candidate_id", "name", "votes", "rank"]
RANK_TAIL = 60  # số dòng cuối của tab rank_* đọc thứ hạng chính thức khi khởi động
RUN_COLS = ["ts", "category", "status", "attempts", "error"]


def make_store(cfg):
    st = cfg["storage"]
    if st["backend"] == "gsheets":
        if not st.get("gsheet_id"):
            raise RuntimeError("STORAGE=gsheets nhưng chưa cấu hình GSHEET_URL trong .env")
        return SheetsStore(st["gsheet_id"], load_credentials(st["credentials_file"]), list(cfg["categories"]))
    return SqliteStore(resolve(st.get("sqlite_path", "data/lsx.db")))


def load_credentials(credentials_file):
    """Khoá service account: ưu tiên biến GOOGLE_SERVICE_ACCOUNT_JSON (dán nguyên nội dung JSON),
    sau đó tới file (GOOGLE_APPLICATION_CREDENTIALS / Secret File trên Render)."""
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if raw:
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise RuntimeError(f"GOOGLE_SERVICE_ACCOUNT_JSON không phải JSON hợp lệ: {e}") from None
    path = resolve(credentials_file)
    if not path.exists():
        raise RuntimeError(
            f"Không tìm thấy khoá service account tại {path}. Trên Render: vào Environment → Secret Files, "
            "thêm file tên đúng 'service_account.json' (Render đặt ở /etc/secrets/), hoặc dán nội dung JSON "
            "vào biến môi trường GOOGLE_SERVICE_ACCOUNT_JSON.")
    return json.loads(path.read_text(encoding="utf-8"))


def _fmt(ts):
    return ts.strftime(TS_FMT) if hasattr(ts, "strftime") else str(ts)


# --------------------------------------------------------------------------- SQLite
class SqliteStore:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS snapshots (
                    ts TEXT NOT NULL, category TEXT NOT NULL, candidate_id TEXT NOT NULL,
                    name TEXT, votes INTEGER NOT NULL, rank INTEGER,
                    PRIMARY KEY (ts, category, candidate_id));
                CREATE TABLE IF NOT EXISTS runs (
                    ts TEXT NOT NULL, category TEXT NOT NULL, status TEXT NOT NULL,
                    attempts INTEGER, error TEXT);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS candidates (
                    category TEXT NOT NULL, candidate_id TEXT NOT NULL, name TEXT,
                    PRIMARY KEY (category, candidate_id));
            """)

    def _conn(self):
        return sqlite3.connect(self.path, timeout=30)

    def save_snapshot(self, ts, category, rows):
        t = _fmt(ts)
        with self._conn() as c:
            c.executemany(
                "INSERT OR REPLACE INTO snapshots VALUES (?,?,?,?,?,?)",
                [(t, category, r["candidate_id"], r["name"], r["votes"], r["rank"]) for r in rows])

    def save_candidates(self, category, rows):
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO candidates VALUES (?,?,?)",
                          [(category, r["candidate_id"], r["name"]) for r in rows])

    def log_run(self, ts, category, status, attempts, error=""):
        with self._conn() as c:
            c.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (_fmt(ts), category, status, attempts, error))

    def load_snapshots(self):
        with self._conn() as c:
            return pd.read_sql_query(f"SELECT {','.join(SNAP_COLS)} FROM snapshots", c)

    def load_runs(self):
        with self._conn() as c:
            return pd.read_sql_query(f"SELECT {','.join(RUN_COLS)} FROM runs", c)

    def set_meta(self, d):
        with self._conn() as c:
            c.executemany("INSERT OR REPLACE INTO meta VALUES (?,?)", [(k, str(v)) for k, v in d.items()])

    def get_meta(self):
        with self._conn() as c:
            return dict(c.execute("SELECT key, value FROM meta").fetchall())


# --------------------------------------------------------------------------- Google Sheets
class SheetsStore:
    """Lưu dạng ngang để giảm số ô: mỗi lượt thu thập = 1 dòng, mỗi nghệ sĩ = 1 cột.

    Worksheet:  candidates | runs | meta | votes_<event> | rank_<event>
    """

    def __init__(self, sheet_id, credentials_info, categories):
        import gspread

        self._gspread = gspread
        gc = gspread.service_account_from_dict(credentials_info)
        self.sh = gc.open_by_key(sheet_id)
        self.categories = categories
        existing = {ws.title: ws for ws in self.sh.worksheets()}
        self.ws = {}
        self.headers = {}
        specs = {"candidates": ["category", "candidate_id", "name"], "runs": RUN_COLS, "meta": ["key", "value"]}
        for cat in categories:
            specs[f"votes_{cat}"] = ["ts"]
            specs[f"rank_{cat}"] = ["ts"]
        # Tiêu đề của mọi tab đã có + toàn bộ tab candidates: đọc chung 1 request (trước đây mỗi tab 1 request)
        have = [t for t in specs if t in existing]
        ranges = [f"'{t}'!1:1" for t in have] + (["'candidates'"] if "candidates" in existing else [])
        got = self.sh.values_batch_get(ranges).get("valueRanges", []) if ranges else []
        heads = {t: (vr.get("values") or [[]])[0] for t, vr in zip(have, got)}
        cand = got[-1].get("values", [])[1:] if "candidates" in existing and got else []
        for title, header in specs.items():
            ws = existing.get(title)
            if ws is None:
                ws = self.sh.add_worksheet(title=title, rows=100, cols=max(len(header), 2))
                ws.update(range_name="A1", values=[header])
                self.headers[title] = list(header)
            else:
                self.headers[title] = [str(h) for h in heads.get(title, [])] or list(header)
            self.ws[title] = ws
        # Sheet mặc định "Sheet1"/"Trang tính1" không dùng tới: để nguyên, không xoá.
        self.known_candidates = {(r[0], str(r[1])) for r in cand if len(r) >= 2}

    def _ensure_columns(self, title, ids):
        header = self.headers[title]
        missing = [i for i in ids if i not in header]
        if not missing:
            return header
        ws = self.ws[title]
        need = len(header) + len(missing)
        if need > ws.col_count:
            ws.add_cols(need - ws.col_count)
        start = self._gspread.utils.rowcol_to_a1(1, len(header) + 1)
        ws.update(range_name=start, values=[missing])
        header.extend(missing)
        return header

    def save_snapshot(self, ts, category, rows):
        t = _fmt(ts)
        ids = [r["candidate_id"] for r in rows]
        for kind, field in (("votes", "votes"), ("rank", "rank")):
            title = f"{kind}_{category}"
            header = self._ensure_columns(title, ids)
            by_id = {r["candidate_id"]: r[field] for r in rows}
            line = [t] + [by_id.get(cid, "") for cid in header[1:]]
            self.ws[title].append_rows([line], value_input_option="RAW", table_range="A1")
        self.save_candidates(category, rows)

    def save_candidates(self, category, rows):
        """Ghi nghệ sĩ mới vào tab `candidates` (đã có thì bỏ qua)."""
        new = [[category, r["candidate_id"], r["name"]] for r in rows
               if (category, r["candidate_id"]) not in self.known_candidates]
        if new:
            self.ws["candidates"].append_rows(new, value_input_option="RAW", table_range="A1")
            self.known_candidates.update((category, r[1]) for r in new)

    def log_run(self, ts, category, status, attempts, error=""):
        self.ws["runs"].append_rows([[_fmt(ts), category, status, attempts, error]],
                                    value_input_option="RAW", table_range="A1")

    def _read_all(self, titles):
        res = self.sh.values_batch_get([f"'{t}'" for t in titles],
                                       params={"valueRenderOption": "UNFORMATTED_VALUE"})
        return {t: vr.get("values", []) for t, vr in zip(titles, res.get("valueRanges", []))}

    @staticmethod
    def _long(values, kind):
        """Bảng ngang (ts + mỗi nghệ sĩ 1 cột) -> dạng dọc [ts, candidate_id, kind]."""
        header = [str(h) for h in values[0]]
        width = len(header)
        body = [list(r[:width]) + [""] * (width - len(r)) for r in values[1:]]
        df = pd.DataFrame(body, columns=header)
        m = df.melt(id_vars="ts", var_name="candidate_id", value_name=kind)
        m[kind] = pd.to_numeric(m[kind].replace("", None), errors="coerce")
        m["ts"] = m["ts"].astype(str)
        m = m.dropna(subset=[kind])
        # 2 collector cùng ghi (vd. máy local + Render) có thể tạo dòng trùng thời điểm: giữ dòng ghi sau
        return m.drop_duplicates(["ts", "candidate_id"], keep="last")

    def load_all(self):
        """(snapshots, runs, meta) chỉ với 2 request: votes_* + candidates + runs + meta, rồi đuôi các tab rank_*."""
        data = self._read_all(["candidates", "runs", "meta"] + [f"votes_{c}" for c in self.categories])
        return self.load_snapshots(data), self._runs_frame(data["runs"]), self._meta_dict(data["meta"])

    def load_snapshots(self, data=None):
        """Đọc tab votes_* đầy đủ; thứ hạng lịch sử tính từ số vote (bằng vote -> cùng hạng),
        còn RANK_TAIL dòng cuối của tab rank_* (gồm snapshot mới nhất) dùng thứ hạng chính thức của 1VOTE.
        Không đọc cả tab rank_* nên tải ít hơn gần một nửa."""
        if data is None:
            data = self._read_all(["candidates"] + [f"votes_{c}" for c in self.categories])
        cand = data["candidates"][1:]
        names = {(r[0], str(r[1])): r[2] for r in cand if len(r) >= 3}
        # Các dòng cuối của tab rank_* (số dòng 2 tab có thể lệch nhau vài dòng nếu có lượt ghi lỗi)
        tail_ranges, tail_cats = [], []
        for cat in self.categories:
            n = len(data[f"votes_{cat}"])
            if n >= 2:
                tail_ranges += [f"'rank_{cat}'!1:1", f"'rank_{cat}'!{max(2, n - RANK_TAIL)}:{n + RANK_TAIL}"]
                tail_cats.append(cat)
        tails = {}
        if tail_ranges:
            vr = self.sh.values_batch_get(tail_ranges, params={"valueRenderOption": "UNFORMATTED_VALUE"}).get("valueRanges", [])
            for i, cat in enumerate(tail_cats):
                head = (vr[2 * i].get("values") or [[]])[0]
                rows = vr[2 * i + 1].get("values", []) if 2 * i + 1 < len(vr) else []
                if head and rows:
                    tails[cat] = self._long([head] + rows, "rank")
        frames = []
        for cat in self.categories:
            values = data[f"votes_{cat}"]
            if len(values) < 2:
                continue
            df = self._long(values, "votes")
            df["rank"] = df.groupby("ts")["votes"].rank(method="min", ascending=False)
            if cat in tails and len(tails[cat]):
                off = tails[cat].set_index(["ts", "candidate_id"])["rank"]
                key = pd.MultiIndex.from_frame(df[["ts", "candidate_id"]])
                official = off.reindex(key).to_numpy()
                df["rank"] = df["rank"].where(pd.isna(official), official)
            df["category"] = cat
            df["name"] = [names.get((cat, cid), cid) for cid in df["candidate_id"]]
            frames.append(df)
        if not frames:
            return pd.DataFrame(columns=SNAP_COLS)
        out = pd.concat(frames, ignore_index=True)
        out["ts"] = out["ts"].astype(str)
        return out[SNAP_COLS]

    def load_runs(self):
        return self._runs_frame(self._read_all(["runs"])["runs"])

    @staticmethod
    def _runs_frame(values):
        if len(values) < 2:
            return pd.DataFrame(columns=RUN_COLS)
        rows = [list(r) + [""] * (len(RUN_COLS) - len(r)) for r in values[1:]]
        return pd.DataFrame([r[:len(RUN_COLS)] for r in rows], columns=RUN_COLS)

    def set_meta(self, d):
        merged = {**self.get_meta(), **{k: str(v) for k, v in d.items()}}
        ws = self.ws["meta"]
        ws.clear()
        ws.update(range_name="A1", values=[["key", "value"]] + [[k, v] for k, v in merged.items()])

    def get_meta(self):
        return self._meta_dict(self._read_all(["meta"])["meta"])

    @staticmethod
    def _meta_dict(values):
        return {str(r[0]): str(r[1]) for r in values[1:] if len(r) >= 2}
