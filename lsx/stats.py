"""Thống kê từ snapshot. Vote tăng = chênh lệch giữa 2 snapshot liên tiếp.

Nguyên tắc với dữ liệu thiếu:
- Chu kỳ thu thập có thể đổi giữa chừng (trang /admin) => dùng `Schedule` để biết chu kỳ tại từng thời điểm.
- Khoảng giữa 2 snapshot dài hơn GAP_FACTOR x chu kỳ => đánh dấu `gap=True`
  (vote tăng trong khoảng đó vẫn là số thật, nhưng không biết rơi vào giờ nào).
- Giờ/ngày không có snapshot nào => giá trị trống (NaN), KHÔNG tính là 0.
"""
import numpy as np
import pandas as pd

GAP_FACTOR = 1.5
RECENT_MARGIN_H = 6  # bảng xếp hạng chỉ cần dữ liệu (khoảng dài nhất + 6 giờ dự phòng) gần nhất

ST_OK = "đủ dữ liệu"
ST_GAP = "có khoảng mất dữ liệu"
ST_PARTIAL = "chưa trọn"
ST_NONE = "không có dữ liệu"


class Schedule:
    """Chu kỳ thu thập theo thời gian: `history` = [(thời điểm đổi, số giây), ...]."""

    def __init__(self, default_seconds, history=()):
        h = sorted((pd.Timestamp(t), float(sec)) for t, sec in history)
        self.default = float(default_seconds)
        self.times = np.array([t.to_datetime64() for t, _ in h], dtype="datetime64[ns]")
        self.secs = np.array([sec for _, sec in h], dtype=float)

    def minutes_at(self, ts):
        v = pd.to_datetime(pd.Series(ts)).values.astype("datetime64[ns]")
        if len(self.times) == 0:
            return np.full(len(v), self.default / 60)
        i = np.searchsorted(self.times, v, side="right") - 1
        return np.where(i >= 0, self.secs[np.maximum(i, 0)], self.default) / 60


def as_schedule(x):
    """Nhận Schedule hoặc số phút (tương thích cách gọi cũ)."""
    return x if isinstance(x, Schedule) else Schedule(float(x) * 60)


def prepare(snap):
    df = snap.copy()
    if df.empty:
        return pd.DataFrame(columns=["ts", "category", "candidate_id", "name", "votes", "rank"])
    df["ts"] = pd.to_datetime(df["ts"])
    df["votes"] = pd.to_numeric(df["votes"], errors="coerce")
    df["rank"] = pd.to_numeric(df["rank"], errors="coerce")
    df["candidate_id"] = df["candidate_id"].astype(str)
    df = df.dropna(subset=["votes"])
    df = df.sort_values(["category", "candidate_id", "ts"]).reset_index(drop=True)
    return compact(df)


CAT_COLS = ("category", "candidate_id", "name")


def compact(df):
    """Cột chữ lặp lại (hạng mục, mã, tên) -> kiểu category: ~1 byte/dòng thay vì cả chuỗi.
    Với ~800k dòng, tiết kiệm vài chục MB RAM (Render free chỉ có 512 MB)."""
    for c in CAT_COLS:
        if c in df.columns and not isinstance(df[c].dtype, pd.CategoricalDtype):
            df[c] = df[c].astype("category")
    return df


def append_rows(a, b):
    """Nối b vào cuối a, giữ kiểu category (gộp danh mục) để không phình RAM."""
    if a.empty:
        return b
    if b.empty:
        return a
    a, b = a.copy(deep=False), b.copy(deep=False)
    for c in CAT_COLS:
        if c in a.columns and c in b.columns:
            ca, cb = a[c].astype("category"), b[c].astype("category")
            cats = ca.cat.categories.union(cb.cat.categories, sort=False)
            a[c], b[c] = ca.cat.set_categories(cats), cb.cat.set_categories(cats)
    return pd.concat([a, b], ignore_index=True)


def names(df):
    return (df.sort_values("ts").groupby(["category", "candidate_id"])["name"].last().rename("name").reset_index())


def intervals(df, schedule):
    """Mỗi dòng = 1 khoảng giữa 2 snapshot liên tiếp của 1 nghệ sĩ."""
    sched = as_schedule(schedule)
    if df.empty:
        return pd.DataFrame(columns=["category", "candidate_id", "name", "ts", "delta", "minutes", "gap"])
    g = df.groupby(["category", "candidate_id"], sort=False, observed=True)
    prev_ts = g["ts"].shift()
    keep = prev_ts.notna().to_numpy()
    prev_ts = prev_ts[keep]
    prev_votes = g["votes"].shift()[keep].to_numpy()
    # Chỉ lấy các cột cần dùng (không sao chép cả bảng nhiều lần như trước)
    out = df.loc[keep, ["category", "candidate_id", "name", "ts"]]
    out["delta"] = df["votes"].to_numpy()[keep] - prev_votes
    out["minutes"] = (out["ts"] - prev_ts).dt.total_seconds() / 60
    # Chu kỳ "mong đợi" = chu kỳ lớn hơn giữa 2 đầu khoảng (tránh báo nhầm lúc vừa đổi chu kỳ)
    expected = np.maximum(sched.minutes_at(prev_ts), sched.minutes_at(out["ts"]))
    out["gap"] = out["minutes"].to_numpy() > expected * GAP_FACTOR
    return out


def gap_list(df, schedule):
    """Các khoảng mất dữ liệu theo hạng mục (dựa trên thời điểm snapshot)."""
    sched = as_schedule(schedule)
    rows = []
    if df.empty:
        return pd.DataFrame(rows, columns=["category", "từ", "đến", "số phút"])
    for cat, g in df.groupby("category"):
        ts = pd.Series(sorted(g["ts"].unique()))
        d = ts.diff().dt.total_seconds() / 60
        expected = np.maximum(sched.minutes_at(ts.shift(1).fillna(ts.iloc[0])), sched.minutes_at(ts))
        for i in np.where(d.to_numpy() > expected * GAP_FACTOR)[0]:
            rows.append({"category": cat, "từ": ts[i - 1], "đến": ts[i], "số phút": round(d[i])})
    return pd.DataFrame(rows, columns=["category", "từ", "đến", "số phút"])


def freq_seconds(freq):
    """'h' / 'D' / số giây -> số giây."""
    if isinstance(freq, (int, float, np.integer)):
        return float(freq)
    return pd.tseries.frequencies.to_offset(freq).nanos / 1e9


def bucketed(iv, freq, by_candidate=True):
    """Gộp vote tăng theo khoảng `freq`: 'h' (giờ), 'D' (ngày) hoặc số giây bất kỳ (vd 30, 900).

    Mỗi khoảng được tính vào giờ/ngày của snapshot kết thúc khoảng đó.
    "Đủ dữ liệu" = không có khoảng mất dữ liệu và các khoảng phủ >= 90% thời lượng giờ/ngày
    (không phụ thuộc chu kỳ thu thập).
    Các giờ/ngày trống được thêm vào với delta = NaN, status = 'không có dữ liệu'.
    """
    cols = ["category", "candidate_id", "name", "bucket", "delta", "status"] if by_candidate \
        else ["category", "bucket", "delta", "status"]
    if iv.empty:
        return pd.DataFrame(columns=cols)
    length = freq_seconds(freq) / 60  # phút
    if not isinstance(freq, str):
        freq = f"{int(freq)}s"
    iv = iv.assign(bucket=iv["ts"].dt.floor(freq))
    if by_candidate:
        keys = ["category", "candidate_id", "bucket"]
        agg = iv.groupby(keys).agg(delta=("delta", "sum"), gap=("gap", "any"), cov=("minutes", "sum")).reset_index()
    else:
        per_ts = iv.groupby(["category", "bucket", "ts"]).agg(
            delta=("delta", "sum"), gap=("gap", "any"), minutes=("minutes", "max")).reset_index()
        agg = per_ts.groupby(["category", "bucket"]).agg(delta=("delta", "sum"), gap=("gap", "any"),
                                                         cov=("minutes", "sum")).reset_index()
    agg["status"] = np.where(agg["gap"], ST_GAP, np.where(agg["cov"] >= length * 0.9, ST_OK, ST_PARTIAL))

    # Bổ sung các giờ/ngày hoàn toàn không có dữ liệu
    frames = []
    for cat, g in agg.groupby("category"):
        full = pd.date_range(g["bucket"].min(), g["bucket"].max(), freq=freq)
        if by_candidate:
            ids = iv.loc[iv["category"] == cat, "candidate_id"].unique()
            grid = pd.MultiIndex.from_product([[cat], ids, full], names=["category", "candidate_id", "bucket"]).to_frame(index=False)
            g = grid.merge(g, on=["category", "candidate_id", "bucket"], how="left")
        else:
            grid = pd.DataFrame({"category": cat, "bucket": full})
            g = grid.merge(g, on=["category", "bucket"], how="left")
        g["status"] = g["status"].fillna(ST_NONE)
        frames.append(g)
    out = pd.concat(frames, ignore_index=True)
    if by_candidate:
        out = out.merge(names(iv), on=["category", "candidate_id"], how="left")
    return out[cols]


def window_gain(df, hours=None, seconds=None):
    """Vote tăng trong `hours` giờ (hoặc `seconds` giây) gần nhất của mỗi nghệ sĩ + tốc độ.

    Mốc so sánh = snapshot gần nhất ở thời điểm (mới nhất - khoảng) trở về trước, nên khi khoảng ngắn hơn
    chu kỳ thu thập thì khoảng thực tế = khoảng cách giữa 2 snapshot cuối.
    Nếu dữ liệu chưa đủ dài thì dùng snapshot sớm nhất. `window_s` / `window_h` = khoảng thực tế.
    """
    span = pd.Timedelta(seconds=seconds) if seconds is not None else pd.Timedelta(hours=hours)
    cols = ["category", "candidate_id", "votes_last", "ts_last", "gain", "window_s", "window_h", "rate_s", "rate_h"]
    if df.empty:
        return pd.DataFrame(columns=cols)
    s = df if df["ts"].is_monotonic_increasing else df.sort_values("ts")
    last = s.groupby(["category", "candidate_id"]).tail(1)[["category", "candidate_id", "ts", "votes"]] \
        .rename(columns={"ts": "ts_last", "votes": "votes_last"})
    first = s.groupby(["category", "candidate_id"]).head(1)[["category", "candidate_id", "ts", "votes"]] \
        .rename(columns={"ts": "ts_first", "votes": "votes_first"})
    q = last.assign(target=last["ts_last"] - span).sort_values("target")
    ref = s[["category", "candidate_id", "ts", "votes"]].rename(columns={"ts": "ts_ref", "votes": "votes_ref"})
    m = pd.merge_asof(q, ref, left_on="target", right_on="ts_ref",  # s đã sắp theo ts
                      by=["category", "candidate_id"], direction="backward")
    m = m.merge(first, on=["category", "candidate_id"], how="left")
    m["ts_ref"] = m["ts_ref"].fillna(m["ts_first"])
    m["votes_ref"] = m["votes_ref"].fillna(m["votes_first"])
    m["gain"] = m["votes_last"] - m["votes_ref"]
    m["window_s"] = (m["ts_last"] - m["ts_ref"]).dt.total_seconds()
    m["window_h"] = m["window_s"] / 3600
    pos = m["window_s"] > 0
    m["rate_s"] = np.where(pos, m["gain"] / m["window_s"].where(pos, 1), np.nan)
    m["rate_h"] = np.where(pos, m["rate_s"] * 3600, 0.0)
    return m[cols]


def leaderboard(df, category, top_n=10, lookback_h=6, win_s=300):
    """Bảng xếp hạng hiện tại + khoảng cách giữa các hạng và tới mốc Top N.

    `win_s`: cột "tăng W" = vote tăng trong `win_s` giây gần nhất, kèm tốc độ vote/giây (`rate_s`).
    """
    d = df[df["category"] == category]
    if d.empty:
        return pd.DataFrame()
    # Chỉ dùng dữ liệu gần đây: các cột "tăng ..." cần tối đa max(24h, lookback, W); thêm 6 giờ dự phòng
    # để vẫn tìm được mốc so sánh khi có khoảng mất dữ liệu. Nhanh và không chậm dần theo lượng lịch sử.
    span_h = max(24, lookback_h, win_s / 3600) + RECENT_MARGIN_H
    d = d[d["ts"] >= d["ts"].max() - pd.Timedelta(hours=span_h)].sort_values("ts")
    last = d.groupby("candidate_id").tail(1).copy()
    last = last.sort_values(["votes", "rank"], ascending=[False, True]).reset_index(drop=True)
    last["hạng"] = last["rank"].astype("Int64")
    v = last["votes"]
    last["cách hạng trên"] = (v.shift(1) - v).astype("Int64")
    last["hơn hạng dưới"] = (v - v.shift(-1)).astype("Int64")
    if len(last) > top_n:
        # Dương = đang hơn hạng N+1 bao nhiêu vote; âm = còn thiếu bao nhiêu để vượt hạng N
        v_top, v_next = v.iloc[top_n - 1], v.iloc[top_n]
        inside = last.index < top_n
        last[f"so với mốc Top {top_n}"] = np.where(inside, v - v_next, -(v_top - v + 1)).astype("int64")
    for h in (1, 24):
        w = window_gain(d, h)[["candidate_id", "gain", "window_h"]].rename(
            columns={"gain": f"tăng {h}h", "window_h": f"_win{h}"})
        last = last.merge(w, on="candidate_id", how="left")
    r = window_gain(d, lookback_h)[["candidate_id", "rate_h"]]
    last = last.merge(r, on="candidate_id", how="left")
    w = window_gain(d, seconds=win_s)[["candidate_id", "gain", "window_s", "rate_s"]].rename(
        columns={"gain": "tăng W", "window_s": "_win_s"})
    last = last.merge(w, on="candidate_id", how="left")
    last["Top"] = np.where(last.index < top_n, f"Top {top_n}", "")
    return last


def compare_to_base(lb, base_id, hours_left=None):
    """So sánh mọi nghệ sĩ với nghệ sĩ làm mốc.

    chênh lệch > 0: người đó đang HƠN mốc; < 0: đang KÉM mốc.
    thay đổi 1h > 0: người đó vừa nới rộng/thu hẹp khoảng cách theo hướng có lợi cho họ.
    giờ bắt kịp: nếu khoảng cách đang bị thu hẹp, sau bao nhiêu giờ thì hai bên bằng nhau
    (theo tốc độ hiện tại); trống nếu khoảng cách đang giãn ra.
    """
    b = lb[lb["candidate_id"] == base_id].iloc[0]
    out = lb[["candidate_id", "hạng", "name", "votes", "tăng 1h", "tăng 24h", "rate_h", "tăng W", "_win_s", "rate_s"]].copy()
    out["chênh lệch"] = (out["votes"] - b["votes"]).astype("int64")
    out["thay đổi 1h"] = out["tăng 1h"] - b["tăng 1h"]
    rate_diff = out["rate_h"].fillna(0) - (0 if pd.isna(b["rate_h"]) else b["rate_h"])
    closing = (out["chênh lệch"] * rate_diff) < 0
    out["giờ bắt kịp"] = np.where(closing, out["chênh lệch"].abs() / rate_diff.abs().where(closing, 1), np.nan)
    if hours_left is not None:
        out["kịp trước khi đóng cổng"] = np.where(out["giờ bắt kịp"].notna(),
                                                  np.where(out["giờ bắt kịp"] <= hours_left, "kịp", "không kịp"), "")
    out["is_base"] = out["candidate_id"] == base_id
    return out, b


def candidate_summary(df, hourly, category):
    """Mỗi nghệ sĩ: tổng tăng, TB/giờ, TB/ngày, giờ cao điểm."""
    d = df[df["category"] == category]
    if d.empty:
        return pd.DataFrame()
    s = d.sort_values("ts")
    g = s.groupby("candidate_id")
    out = pd.DataFrame({
        "name": g["name"].last(),
        "votes": g["votes"].last(),
        "tăng từ khi theo dõi": g["votes"].last() - g["votes"].first(),
        "số giờ theo dõi": (g["ts"].last() - g["ts"].first()).dt.total_seconds() / 3600,
    })
    hrs = out["số giờ theo dõi"].where(out["số giờ theo dõi"] > 0)
    out["TB 1 giờ"] = out["tăng từ khi theo dõi"] / hrs
    out["TB 1 ngày"] = out["TB 1 giờ"] * 24
    h = hourly[(hourly["category"] == category) & (hourly["status"] == ST_OK)]
    if not h.empty:
        idx = h.groupby("candidate_id")["delta"].idxmax()
        peak = h.loc[idx, ["candidate_id", "bucket", "delta"]].set_index("candidate_id")
        out["giờ cao điểm"] = peak["bucket"]
        out["vote giờ cao điểm"] = peak["delta"]
    else:
        out["giờ cao điểm"] = pd.NaT
        out["vote giờ cao điểm"] = np.nan
    return out.reset_index().sort_values("votes", ascending=False)


def hour_of_day_profile(cat_hourly):
    """Trung bình vote tăng theo khung giờ trong ngày (0-23), chỉ dùng giờ đủ dữ liệu."""
    h = cat_hourly[cat_hourly["status"] == ST_OK]
    if h.empty:
        return pd.DataFrame(columns=["giờ", "TB vote", "số ngày"])
    p = h.groupby(h["bucket"].dt.hour)["delta"].agg(["mean", "count"]).reset_index()
    p.columns = ["giờ", "TB vote", "số ngày"]
    return p
