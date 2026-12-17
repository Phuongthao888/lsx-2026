"""Dashboard theo dõi bình chọn Làn Sóng Xanh 2026.  Chạy: streamlit run app.py"""
import hmac
import io
import os
from datetime import datetime

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st

from lsx import money, stats
from lsx.config import TS_FMT, load_config, now_vn
from lsx.storage import make_store

st.set_page_config(page_title="Theo dõi bình chọn LSX 2026", page_icon="📊", layout="wide")

# Bảng màu phân loại (thứ tự cố định, đã kiểm tra cho người mù màu ở các cặp liền kề)
PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
MUTED = "#b5c7dc"
EST = "giá trị ước tính"
TIME_AXIS = alt.Axis(format="%Hh %d/%m", labelAngle=0)

_pw = os.environ.get("APP_PASSWORD")
if _pw and not st.session_state.get("authed"):
    entered = st.text_input("Mật khẩu", type="password")
    if entered and hmac.compare_digest(entered, _pw):
        st.session_state.authed = True
        st.rerun()
    elif entered:
        st.error("Sai mật khẩu.")
    st.stop()

cfg = load_config()
INTERVAL = int(cfg.get("poll_interval_minutes", 5))
TOP_N = int(cfg.get("top_n", 10))


# ----------------------------------------------------------------------------- helpers
def fmt_int(x):
    if x is None or pd.isna(x):
        return "–"
    return f"{int(round(x)):,}".replace(",", ".")


def fmt_vnd(x):
    return "–" if x is None or pd.isna(x) else fmt_int(x) + " ₫"


def fmt_range(r):
    """Khoảng tiền rút gọn, vd '580,3–725,4 tr ₫'."""
    if r is None:
        return "chưa có giá gói"
    lo, hi = r
    div, unit = (1e9, " tỷ") if hi >= 1e9 else (1e6, " tr") if hi >= 1e6 else (1, "")
    f = (lambda x: f"{x / div:.1f}".replace(".", ",")) if div > 1 else fmt_int
    return f"{f(lo)}{unit} ₫" if round(lo) == round(hi) else f"{f(lo)}–{f(hi)}{unit} ₫"


@st.cache_resource
def get_store():
    return make_store(cfg)


@st.cache_data(ttl=120, show_spinner="Đang tải dữ liệu…")
def load_data():
    s = get_store()
    return s.load_snapshots(), s.load_runs(), s.get_meta()


def footer():
    f = cfg.get("footer", {})
    st.divider()
    st.markdown(
        "<div style='text-align:center;color:#666;font-size:0.9rem;padding-bottom:1rem'>"
        f"Author: <b>{f.get('author', '')}</b> &nbsp;·&nbsp; Nhà tài trợ: <b>{f.get('sponsor', '')}</b>"
        "</div>", unsafe_allow_html=True)


# ----------------------------------------------------------------------------- navbar
# Mỗi tab trên navbar là 1 hạng mục; cùng dùng chung phần hiển thị bên dưới.
_NAV = {"EVENT_jufqd": ("Nghệ sĩ Nữ", "nu"), "EVENT_WigVk": ("Nghệ sĩ Nam", "nam")}
_selected = {}


def _make_page(event_id, is_default):
    def _page():
        _selected["cat"] = event_id
    title, path = _NAV.get(event_id, (cfg["categories"][event_id], event_id.lower()))
    return st.Page(_page, title=title, url_path=path, default=is_default)


_order = sorted(cfg["categories"], key=lambda k: list(_NAV).index(k) if k in _NAV else 99)
st.navigation([_make_page(e, i == 0) for i, e in enumerate(_order)], position="top").run()
cat = _selected["cat"]

# ----------------------------------------------------------------------------- data
try:
    snap_raw, runs, meta = load_data()
except Exception as e:  # lỗi kết nối kho dữ liệu
    st.error(f"Không đọc được kho dữ liệu ({cfg['storage']['backend']}): {e}")
    footer()
    st.stop()

df = stats.prepare(snap_raw)
cat_names = {k: meta.get(f"name:{k}", v) for k, v in cfg["categories"].items()}
event_end = datetime.strptime(meta.get("event_end", cfg["event_end_fallback"]), TS_FMT)
event_start = datetime.strptime(meta.get("event_start", cfg["event_start_fallback"]), TS_FMT)

# ----------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("Làn Sóng Xanh 2026")
    lookback = st.number_input("Tốc độ tăng tính trên (giờ gần nhất)", 1, 72,
                               int(cfg["calculator"].get("lookback_hours", 6)))
    if st.button("Tải lại dữ liệu", width="stretch"):
        load_data.clear()
        st.rerun()
    now = now_vn()
    st.caption(f"Cổng mở: {event_start:%H:%M %d/%m/%Y}  \nCổng đóng: {event_end:%H:%M %d/%m/%Y}")
    left = event_end - now
    if left.total_seconds() > 0:
        st.caption(f"Còn lại: {left.days} ngày {left.seconds // 3600} giờ {left.seconds % 3600 // 60} phút")
    else:
        st.caption("Cổng đã đóng.")
    if not df.empty:
        st.caption(f"Snapshot mới nhất: {df['ts'].max():%H:%M:%S %d/%m}")
    st.caption("Dữ liệu tự làm mới mỗi 2 phút. Chỉ đọc, không vote.")

st.title(cat_names[cat])

# Bảng giá: lấy từ config, có thể sửa tạm thời ngay trên giao diện
if "packages" not in st.session_state:
    st.session_state.packages = pd.DataFrame(
        money.normalize_packages(cfg["pricing"]["packages"]) or [], columns=["name", "votes", "price"])
packages = st.session_state.packages.to_dict("records")
rate_range = money.per_vote_range(packages)

if df.empty or cat not in set(df["category"]):
    st.info("Chưa có snapshot nào. Collector bắt đầu ghi từ 10 phút trước giờ mở cổng "
            f"({event_start:%H:%M %d/%m/%Y}). Chạy thử ngay: `python collect.py --once`.")
    footer()
    st.stop()

iv = stats.intervals(df, INTERVAL)
hourly_c = stats.bucketed(iv, "h", INTERVAL, by_candidate=True)
hourly_cat = stats.bucketed(iv, "h", INTERVAL, by_candidate=False)
daily_c = stats.bucketed(iv, "D", INTERVAL, by_candidate=True)
daily_cat = stats.bucketed(iv, "D", INTERVAL, by_candidate=False)
lb = stats.leaderboard(df, cat, TOP_N, lookback)
dcat = df[df["category"] == cat]

# Nghệ sĩ làm mốc so sánh (nhớ riêng cho từng hạng mục, kể cả khi chuyển tab navbar)
names_all = lb["name"].tolist()
_keep = f"base_keep_{cat}"
if st.session_state.get(_keep) not in names_all:
    want = str(cfg.get("baseline_artist", "")).strip().lower()
    st.session_state[_keep] = next((n for n in names_all if n.strip().lower() == want), names_all[0])
base_name = st.selectbox("Nghệ sĩ làm mốc so sánh", names_all, index=names_all.index(st.session_state[_keep]),
                         help="Mọi khoảng cách trong tab \"So sánh với mốc\" tính theo nghệ sĩ này.")
st.session_state[_keep] = base_name
base_id = lb.loc[lb["name"] == base_name, "candidate_id"].iloc[0]
hours_left_now = max((event_end - now_vn()).total_seconds() / 3600, 0)

tabs = st.tabs([f"So sánh với {base_name}", "Bảng xếp hạng", "Theo giờ / ngày", "Thống kê nghệ sĩ", "Máy tính chi phí",
                "Xuất dữ liệu", "Tình trạng thu thập"])

# ============================================================================= 0. So sánh với mốc
with tabs[0]:
    cmp, b = stats.compare_to_base(lb, base_id, hours_left_now)
    pos = int(cmp.index[cmp["is_base"]][0])
    above = cmp.iloc[pos - 1] if pos > 0 else None
    below = cmp.iloc[pos + 1] if pos + 1 < len(cmp) else None
    c = st.columns(5)
    c[0].metric(f"Hạng của {base_name}", fmt_int(b["hạng"]), help="Theo thứ tự trên trang bình chọn")
    c[1].metric("Tổng vote", fmt_int(b["votes"]))
    c[2].metric("Cách Top 1", "Đang Top 1" if pos == 0 else fmt_int(cmp.iloc[0]["chênh lệch"]),
                help="Số vote Top 1 đang hơn mốc")
    c[3].metric("Cách người ngay trên", "–" if above is None else fmt_int(above["chênh lệch"]),
                help=None if above is None else f"{above['name']}")
    c[4].metric("Hơn người ngay dưới", "–" if below is None else fmt_int(-below["chênh lệch"]),
                help=None if below is None else f"{below['name']}")
    if len(lb) > TOP_N:
        top_gap = lb.loc[lb["candidate_id"] == base_id, f"so với mốc Top {TOP_N}"].iloc[0]
        st.caption((f"{base_name} đang trong Top {TOP_N}, hơn hạng {TOP_N + 1} **{fmt_int(top_gap)}** vote."
                    if top_gap >= 0 else
                    f"{base_name} còn thiếu **{fmt_int(-top_gap)}** vote để vượt hạng {TOP_N}."))

    def _describe(r):
        if r["is_base"]:
            return "— mốc —"
        d = r["chênh lệch"]
        if d > 0:
            return f"Hơn {base_name} {fmt_int(d)} vote"
        if d < 0:
            return f"Kém {base_name} {fmt_int(-d)} vote"
        return f"Bằng {base_name}"

    view = cmp.assign(**{
        "so với mốc": cmp.apply(_describe, axis=1),
        "giờ bắt kịp": cmp["giờ bắt kịp"].map(lambda h: "" if pd.isna(h) else f"{h:.1f} giờ".replace(".", ",")),
    })
    view = view[["hạng", "name", "votes", "chênh lệch", "so với mốc", "thay đổi 1h", "rate_h",
                 "giờ bắt kịp", "kịp trước khi đóng cổng"]].rename(columns={
        "name": "Nghệ sĩ", "votes": "Tổng vote", "chênh lệch": f"chênh lệch với {base_name}",
        "rate_h": f"Tốc độ (vote/giờ, {lookback}h)"})
    st.dataframe(
        view.style.apply(lambda r: ["background-color:#e8f1fc;font-weight:600" if cmp.loc[r.name, "is_base"]
                                    else "" for _ in r], axis=1),
        hide_index=True, width="stretch", height=min(38 * (len(view) + 1), 760),
        column_config={
            "Tổng vote": st.column_config.NumberColumn(format="localized"),
            f"chênh lệch với {base_name}": st.column_config.NumberColumn(format="localized"),
            "thay đổi 1h": st.column_config.NumberColumn(format="localized"),
            f"Tốc độ (vote/giờ, {lookback}h)": st.column_config.NumberColumn(format="%.1f"),
        })
    st.caption(f"Chênh lệch > 0: người đó đang hơn {base_name}; < 0: đang kém {base_name}. "
               f"Thay đổi 1h: khoảng cách vừa thay đổi bao nhiêu trong 1 giờ qua (> 0 là người đó vừa kéo lợi thế về phía mình). "
               f"Giờ bắt kịp: nếu khoảng cách đang bị thu hẹp thì sau bao nhiêu giờ hai bên bằng nhau, theo tốc độ {lookback} giờ gần nhất "
               f"(còn {hours_left_now:.1f} giờ đến khi đóng cổng).")

    chart_df = cmp.assign(phía=np.where(cmp["chênh lệch"] > 0, f"Đứng trên {base_name}",
                                         np.where(cmp["chênh lệch"] < 0, f"Đứng dưới {base_name}", "Mốc")))
    side_domain = [f"Đứng trên {base_name}", f"Đứng dưới {base_name}", "Mốc"]
    bars = alt.Chart(chart_df).mark_bar(cornerRadiusEnd=4).encode(
        y=alt.Y("name:N", sort=list(chart_df["name"]), title=None, axis=alt.Axis(labelOverlap=False)),
        x=alt.X("chênh lệch:Q", title=f"Chênh lệch vote so với {base_name}"),
        color=alt.Color("phía:N", title=None, scale=alt.Scale(domain=side_domain,
                                                             range=[PALETTE[0], PALETTE[1], "#666666"]),
                        legend=alt.Legend(orient="top")),
        tooltip=[alt.Tooltip("hạng:Q", title="Hạng"), alt.Tooltip("name:N", title="Nghệ sĩ"),
                 alt.Tooltip("votes:Q", title="Tổng vote", format=",.0f"),
                 alt.Tooltip("chênh lệch:Q", title=f"Chênh lệch với {base_name}", format="+,.0f")])
    rule = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color="#666666").encode(x="x:Q")
    st.altair_chart((bars + rule).properties(height=max(22 * len(chart_df), 200)), width="stretch")

# ============================================================================= 1. Bảng xếp hạng
with tabs[1]:
    hc = hourly_cat[hourly_cat["category"] == cat]
    total = lb["votes"].sum()
    g1, g24 = lb["tăng 1h"].sum(), lb["tăng 24h"].sum()
    c = st.columns([1, 1, 1, 1.7])
    c[0].metric("Tổng vote hạng mục", fmt_int(total))
    c[1].metric("Tăng 1 giờ qua", fmt_int(g1))
    c[2].metric("Tăng 24 giờ qua", fmt_int(g24))
    c[3].metric(f"24 giờ qua quy ra tiền ({EST})", fmt_range(money.estimate_vnd(g24, packages)))
    win = lb["_win24"].max()
    if pd.notna(win) and win < 23.5:
        st.caption(f"Mới có {win:.1f} giờ dữ liệu, nên số \"24 giờ\" đang tính trên {win:.1f} giờ.")

    cols = ["hạng", "name", "votes", "cách hạng trên", f"so với mốc Top {TOP_N}",
            "tăng 1h", "tăng 24h", "rate_h", "Top"]
    view = lb[[c_ for c_ in cols if c_ in lb]].rename(columns={
        "name": "Nghệ sĩ", "votes": "Tổng vote", "rate_h": f"Tốc độ (vote/giờ, {lookback}h)"})
    st.dataframe(
        view, hide_index=True, width="stretch", height=min(38 * (len(view) + 1), 760),
        column_config={
            "Tổng vote": st.column_config.NumberColumn(format="localized"),
            "cách hạng trên": st.column_config.NumberColumn(format="localized"),
            f"so với mốc Top {TOP_N}": st.column_config.NumberColumn(format="localized"),
            "tăng 1h": st.column_config.NumberColumn(format="localized"),
            "tăng 24h": st.column_config.NumberColumn(format="localized"),
            f"Tốc độ (vote/giờ, {lookback}h)": st.column_config.NumberColumn(format="%.1f"),
        })
    st.caption(f"Đường Top {TOP_N}: hạng {TOP_N} có {fmt_int(lb['votes'].iloc[TOP_N - 1]) if len(lb) >= TOP_N else '–'} vote. "
               f"Cột \"so với mốc Top {TOP_N}\": số dương = đang hơn hạng {TOP_N + 1} bao nhiêu vote; "
               f"số âm = còn thiếu bao nhiêu vote để vượt hạng {TOP_N} hiện tại (chưa tính đối thủ tăng thêm, "
               "xem tab Máy tính chi phí).")

# ============================================================================= 2. Theo giờ / ngày
with tabs[2]:
    st.subheader("Toàn hạng mục: vote tăng theo giờ")
    hc = hourly_cat[hourly_cat["category"] == cat].copy()
    hc["VND (ước tính, thấp)"] = hc["delta"] * (rate_range[0] if rate_range else float("nan"))
    bar = alt.Chart(hc.dropna(subset=["delta"])).mark_bar(
        cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=PALETTE[0]).encode(
        x=alt.X("bucket:T", title="Giờ (giờ Việt Nam)", axis=TIME_AXIS),
        y=alt.Y("delta:Q", title="Vote tăng"),
        opacity=alt.condition(alt.datum.status == stats.ST_OK, alt.value(1), alt.value(0.4)),
        tooltip=[alt.Tooltip("bucket:T", title="Giờ", format="%H:00 %d/%m"),
                 alt.Tooltip("delta:Q", title="Vote tăng", format=",.0f"),
                 alt.Tooltip("status:N", title="Dữ liệu"),
                 alt.Tooltip("VND (ước tính, thấp):Q", format=",.0f")],
    ).properties(height=280)
    st.altair_chart(bar, width="stretch")
    nodata = hc[hc["status"] == stats.ST_NONE]
    st.caption("Cột mờ = giờ chưa trọn hoặc có khoảng mất dữ liệu (vote của khoảng mất được dồn vào giờ có snapshot kế tiếp). "
               + (f"**{len(nodata)} giờ không có dữ liệu** (để trống, không tính là 0)." if len(nodata) else ""))

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("Theo ngày")
        dc = daily_cat[daily_cat["category"] == cat].copy()
        dc["ngày"] = dc["bucket"].dt.strftime("%d/%m")
        st.altair_chart(alt.Chart(dc.dropna(subset=["delta"])).mark_bar(
            cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=PALETTE[0]).encode(
            x=alt.X("ngày:O", title="Ngày", sort=None, axis=alt.Axis(labelAngle=0)), y=alt.Y("delta:Q", title="Vote tăng"),
            opacity=alt.condition(alt.datum.status == stats.ST_OK, alt.value(1), alt.value(0.4)),
            tooltip=[alt.Tooltip("ngày:O"), alt.Tooltip("delta:Q", title="Vote tăng", format=",.0f"),
                     alt.Tooltip("status:N", title="Dữ liệu")]).properties(height=240), width="stretch")
    with c2:
        st.subheader("Khung giờ cao điểm trong ngày")
        prof = stats.hour_of_day_profile(hc)
        if prof.empty:
            st.caption("Chưa có giờ nào đủ dữ liệu.")
        else:
            st.altair_chart(alt.Chart(prof).mark_bar(
                cornerRadiusTopLeft=4, cornerRadiusTopRight=4, color=PALETTE[0]).encode(
                x=alt.X("giờ:O", title="Khung giờ", axis=alt.Axis(labelAngle=0)), y=alt.Y("TB vote:Q", title="TB vote tăng / giờ"),
                tooltip=[alt.Tooltip("giờ:O", title="Khung giờ"),
                         alt.Tooltip("TB vote:Q", format=",.0f"), alt.Tooltip("số ngày:Q")]
            ).properties(height=240), width="stretch")

    st.subheader("So sánh nghệ sĩ")
    all_names = lb["name"].tolist()
    picked = st.multiselect("Chọn tối đa 8 nghệ sĩ", all_names, default=list(dict.fromkeys([base_name] + all_names[:4])), max_selections=8)
    if picked:
        color = alt.Color("name:N", title="Nghệ sĩ", scale=alt.Scale(domain=picked, range=PALETTE[:len(picked)]))
        mode = st.radio("Hiển thị", ["Tổng vote", "Vote tăng theo giờ"], horizontal=True)
        if mode == "Tổng vote":
            s = dcat[dcat["name"].isin(picked)].sort_values("ts").copy()
            gap = s.groupby("name")["ts"].diff().dt.total_seconds() / 60 > INTERVAL * stats.GAP_FACTOR
            s["đoạn"] = gap.astype(int).groupby(s["name"]).cumsum()
            ch = alt.Chart(s).mark_line(strokeWidth=2).encode(
                x=alt.X("ts:T", title="Thời gian", axis=TIME_AXIS), y=alt.Y("votes:Q", title="Tổng vote"),
                color=color, detail="đoạn:N",
                tooltip=[alt.Tooltip("name:N", title="Nghệ sĩ"), alt.Tooltip("ts:T", title="Lúc", format="%H:%M %d/%m"),
                         alt.Tooltip("votes:Q", title="Tổng vote", format=",.0f")])
        else:
            s = hourly_c[(hourly_c["category"] == cat) & hourly_c["name"].isin(picked)].sort_values("bucket").copy()
            s["đoạn"] = (s["status"] == stats.ST_NONE).astype(int).groupby(s["name"]).cumsum()
            s = s[s["status"] != stats.ST_NONE]
            ch = alt.Chart(s).mark_line(strokeWidth=2, point=alt.OverlayMarkDef(size=40)).encode(
                x=alt.X("bucket:T", title="Giờ", axis=TIME_AXIS), y=alt.Y("delta:Q", title="Vote tăng"),
                color=color, detail="đoạn:N",
                tooltip=[alt.Tooltip("name:N", title="Nghệ sĩ"), alt.Tooltip("bucket:T", title="Giờ", format="%H:00 %d/%m"),
                         alt.Tooltip("delta:Q", title="Vote tăng", format=",.0f"), alt.Tooltip("status:N", title="Dữ liệu")])
        st.altair_chart(ch.properties(height=340), width="stretch")
        st.caption("Đường bị ngắt ở những khoảng mất dữ liệu.")

    with st.expander("Xem bảng số liệu theo giờ / ngày"):
        t = hourly_c[hourly_c["category"] == cat].pivot_table(index="bucket", columns="name", values="delta", aggfunc="sum")
        st.write("Vote tăng theo giờ (ô trống = không có dữ liệu)")
        st.dataframe(t, width="stretch")
        t2 = daily_c[daily_c["category"] == cat].pivot_table(index="bucket", columns="name", values="delta", aggfunc="sum")
        st.write("Vote tăng theo ngày")
        st.dataframe(t2, width="stretch")

# ============================================================================= 3. Thống kê nghệ sĩ
with tabs[3]:
    summ = stats.candidate_summary(df, hourly_c, cat)
    if rate_range:
        summ[f"TB 1 ngày quy ra tiền ({EST}, thấp)"] = summ["TB 1 ngày"] * rate_range[0]
        summ[f"TB 1 ngày quy ra tiền ({EST}, cao)"] = summ["TB 1 ngày"] * rate_range[1]
    st.dataframe(
        summ.drop(columns=["candidate_id"]).rename(columns={"name": "Nghệ sĩ", "votes": "Tổng vote"}),
        hide_index=True, width="stretch",
        column_config={
            "TB 1 giờ": st.column_config.NumberColumn(format="%.1f"),
            "TB 1 ngày": st.column_config.NumberColumn(format="%.0f"),
            "số giờ theo dõi": st.column_config.NumberColumn(format="%.1f"),
            "giờ cao điểm": st.column_config.DatetimeColumn(format="HH:00 DD/MM"),
        })
    st.caption("TB 1 giờ = (vote hiện tại − vote lúc bắt đầu theo dõi) / số giờ theo dõi. "
               "Giờ cao điểm chỉ xét những giờ đủ dữ liệu. "
               f"Tiền là {EST}: thấp = theo gói rẻ nhất/vote, cao = theo gói đắt nhất/vote; "
               "thực tế có vote miễn phí trên app 1Zone nên số tiền thật có thể thấp hơn.")

# ============================================================================= 4. Máy tính chi phí
with tabs[4]:
    st.subheader("Bảng giá gói vote")
    st.caption("Lấy từ `config.yaml` (mục pricing.packages). Có thể sửa tạm ở đây; muốn lưu lâu dài hãy sửa file config.")
    edited = st.data_editor(st.session_state.packages, num_rows="dynamic", width="stretch",
                            column_config={"name": "Tên gói",
                                           "votes": st.column_config.NumberColumn("Số vote", min_value=1, step=1),
                                           "price": st.column_config.NumberColumn("Giá (VND)", min_value=0, step=1000)},
                            key="pkg_editor")
    packages = edited.to_dict("records")
    st.session_state.packages = edited

    st.subheader("Cần bao nhiêu vote, tốn bao nhiêu?")
    names_list = lb["name"].tolist()
    ids = dict(zip(lb["name"], lb["candidate_id"]))
    c1, c2 = st.columns(2)
    me_name = c1.selectbox("Nghệ sĩ của bạn", names_list, index=names_list.index(base_name))
    goal = c2.radio("Mục tiêu", [f"Vào / giữ Top {TOP_N}", "Vượt một nghệ sĩ khác"])
    rival = None
    if goal.startswith("Vượt"):
        rival = c2.selectbox("Vượt ai?", [n for n in names_list if n != me_name])
    c3, c4, c5 = st.columns(3)
    hours_left = max((event_end - now_vn()).total_seconds() / 3600, 0)
    hours_left = c3.number_input("Số giờ còn lại đến khi đóng cổng", 0.0, 500.0, round(hours_left, 1), step=1.0)
    include_own = c4.checkbox("Tính cả vote tự nhiên của nghệ sĩ mình sẽ tăng", value=True)
    margin = c5.number_input("Dự phòng (%)", 0, 200, int(cfg["calculator"].get("safety_margin_percent", 5)))

    res = money.plan_target(lb, ids[me_name], "pass" if rival else "top", ids.get(rival), TOP_N,
                            hours_left, include_own, margin)
    m = st.columns(3)
    m[0].metric("Cần thêm nếu đóng cổng ngay", fmt_int(res["need_now"]))
    m[1].metric("Cần thêm đến hạn (có tính tốc độ đối thủ)", fmt_int(res["need_deadline"]))
    m[2].metric(f"Kèm dự phòng {margin}%", fmt_int(res["need_safe"]))
    st.markdown(
        f"- **{res['me_name']}**: {fmt_int(res['me_votes'])} vote, tốc độ {res['me_rate']:.1f} vote/giờ "
        f"→ dự kiến {fmt_int(res['my_final'])} lúc đóng cổng{'' if include_own else ' (không tính tăng tự nhiên)'}.\n"
        f"- **Mốc cần vượt: {res['target_name']}**: hiện {fmt_int(res['target_now'])}, tốc độ {res['target_rate']:.1f} vote/giờ "
        f"→ dự kiến {fmt_int(res['target_final'])} sau {hours_left:.1f} giờ.\n"
        f"- Tốc độ tính trên {lookback} giờ gần nhất. Đây là dự báo tuyến tính; đối thủ có thể tăng đột biến vào giờ chót.")
    combo = money.cheapest_combo(packages, res["need_safe"])
    if combo is None:
        st.warning("Chưa có bảng giá gói vote. Điền bảng phía trên (hoặc trong config.yaml) để tính tiền.")
    elif res["need_safe"] == 0:
        st.success("Theo dự báo hiện tại, không cần mua thêm.")
    else:
        st.success(f"Tổ hợp gói rẻ nhất cho {fmt_int(res['need_safe'])} vote: "
                   + ", ".join(f"{n} × {c}" for n, c in combo["items"].items())
                   + f" → **{fmt_vnd(combo['cost'])}** (được {fmt_int(combo['votes'])} vote).")
        now_combo = money.cheapest_combo(packages, res["need_now"])
        st.caption(f"Nếu chỉ cần vượt ngay bây giờ ({fmt_int(res['need_now'])} vote): {fmt_vnd(now_combo['cost'])}.")

# ============================================================================= 5. Xuất dữ liệu
with tabs[5]:
    st.write("Xuất toàn bộ dữ liệu (cả 2 hạng mục). Thời gian là giờ Việt Nam.")
    snap_out = df.assign(hạng_mục=df["category"].map(cfg["categories"]))
    hourly_out = hourly_c.assign(hạng_mục=hourly_c["category"].map(cfg["categories"]))
    daily_out = daily_c.assign(hạng_mục=daily_c["category"].map(cfg["categories"]))
    c1, c2, c3, c4 = st.columns(4)
    c1.download_button("Snapshot (CSV)", snap_out.to_csv(index=False).encode("utf-8-sig"),
                       "lsx_snapshots.csv", "text/csv", width="stretch")
    c2.download_button("Vote theo giờ (CSV)", hourly_out.to_csv(index=False).encode("utf-8-sig"),
                       "lsx_theo_gio.csv", "text/csv", width="stretch")
    c3.download_button("Vote theo ngày (CSV)", daily_out.to_csv(index=False).encode("utf-8-sig"),
                       "lsx_theo_ngay.csv", "text/csv", width="stretch")

    @st.cache_data(ttl=120, show_spinner="Đang tạo file Excel…")
    def build_excel(_key):
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xw:
            for k in cfg["categories"]:
                b = stats.leaderboard(df, k, TOP_N, lookback)
                if not b.empty:
                    b.drop(columns=[c_ for c_ in b if c_.startswith("_")]).to_excel(xw, sheet_name=f"BXH_{k}"[:31], index=False)
            hourly_out.to_excel(xw, sheet_name="Theo giờ", index=False)
            daily_out.to_excel(xw, sheet_name="Theo ngày", index=False)
            runs.to_excel(xw, sheet_name="Nhật ký thu thập", index=False)
            if len(snap_out) < 1_000_000:
                snap_out.to_excel(xw, sheet_name="Snapshot", index=False)
        return buf.getvalue()

    c4.download_button("Tất cả (Excel)", build_excel(str(df["ts"].max())), "lsx_2026.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch")

# ============================================================================= 6. Tình trạng thu thập
with tabs[6]:
    r = runs.copy()
    if not r.empty:
        r["ts"] = pd.to_datetime(r["ts"])
        errs = r[r["status"] != "ok"]
        c = st.columns(3)
        c[0].metric("Lượt thu thập thành công", fmt_int((r["status"] == "ok").sum()))
        c[1].metric("Lượt lỗi (mất dữ liệu)", fmt_int(len(errs)))
        c[2].metric("Lượt gần nhất", f"{r['ts'].max():%H:%M %d/%m}")
        last_ok = r[r["status"] == "ok"]["ts"].max()
        if pd.notna(last_ok) and (now_vn() - last_ok).total_seconds() > INTERVAL * 60 * 3 and now_vn() < event_end:
            st.error(f"Collector có thể đã dừng: lượt thành công cuối lúc {last_ok:%H:%M %d/%m}.")
    gaps = stats.gap_list(df, INTERVAL)
    st.subheader("Các khoảng mất dữ liệu")
    if gaps.empty:
        st.success("Chưa có khoảng mất dữ liệu nào.")
    else:
        st.dataframe(gaps.assign(category=gaps["category"].map(cfg["categories"])), hide_index=True, width="stretch")
        st.caption("Vote tăng trong các khoảng này vẫn được tính (lấy chênh lệch 2 đầu), nhưng không chia được theo giờ.")
    st.subheader("Lượt lỗi gần đây")
    if r.empty or r[r["status"] != "ok"].empty:
        st.caption("Không có.")
    else:
        st.dataframe(r[r["status"] != "ok"].sort_values("ts", ascending=False).head(100), hide_index=True, width="stretch")
    st.caption(f"Kho dữ liệu: {cfg['storage']['backend']}. Chu kỳ: {INTERVAL} phút.")

footer()
