/* LSX 2026 VOTE MONITOR – giao diện (JS thuần + Chart.js) */
(() => {
  'use strict';

  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const NAV = { EVENT_jufqd: 'Nghệ sĩ Nữ', EVENT_WigVk: 'Nghệ sĩ Nam' };
  const NAV_ORDER = ['EVENT_jufqd', 'EVENT_WigVk'];
  const REFRESH_MS = 60_000;
  const S = {
    meta: null, cat: null, data: null, series: null, status: null,
    tab: store('lsx-tab') || 'compare', artistMode: 'total', picked: {}, charts: {}, packages: [],
  };

  // ------------------------------------------------------------------ tiện ích
  function store(k, v) {
    try {
      if (v === undefined) return localStorage.getItem(k);
      if (v === null) localStorage.removeItem(k); else localStorage.setItem(k, v);
    } catch (e) { return null; }
  }
  const nf = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 });
  const isNum = (x) => x !== null && x !== undefined && !Number.isNaN(x);
  const fmtInt = (x) => isNum(x) ? nf.format(Math.round(x)) : '–';
  const fmt1 = (x) => isNum(x) ? nf1.format(x) : '–';
  const fmtSigned = (x) => !isNum(x) ? '–' : (x > 0 ? '+' : '') + fmtInt(x);
  // Chênh lệch: ▲ +N (xanh, cao hơn) / ▼ −N (đỏ, thấp hơn)
  const fmtDiff = (x) => !isNum(x) ? '–' : x > 0 ? `▲ +${fmtInt(x)}` : x < 0 ? `▼ −${fmtInt(-x)}` : '0';
  const diffCls = (v) => !isNum(v) ? '' : v > 0 ? 'pos' : v < 0 ? 'neg' : '';
  const fmtInterval = (sec) => fmtDur(sec);
  const nf2 = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmt2 = (x) => isNum(x) ? nf2.format(x) : '–';
  // Vote tăng: +N (xanh)
  const fmtGain = (x) => !isNum(x) ? '–' : x > 0 ? `+${fmtInt(x)}` : fmtInt(x);
  const gainCls = (v) => isNum(v) && v > 0 ? 'gain' : '';
  // Thời lượng dễ đọc: 30 giây, 2 phút 30 giây, 1 giờ, 1 ngày
  function fmtDur(sec) {
    if (!isNum(sec)) return '–';
    sec = Math.round(sec);
    const parts = [[86400, 'ngày'], [3600, 'giờ'], [60, 'phút'], [1, 'giây']];
    const out = [];
    for (const [n, u] of parts) { if (sec >= n) { out.push(`${Math.floor(sec / n)} ${u}`); sec %= n; } if (out.length === 2) break; }
    return out.join(' ') || '0 giây';
  }
  // Ô nhập số + ô chọn đơn vị
  function setDur(valEl, unitEl, sec) {
    const units = [...unitEl.options].map((o) => Number(o.value)).sort((a, b) => b - a);
    const u = units.find((x) => sec >= x && sec % x === 0) || units[units.length - 1];
    unitEl.value = String(u); valEl.value = sec ? sec / u : '';
  }
  const getDur = (valEl, unitEl) => Math.round((Number(valEl.value) || 0) * Number(unitEl.value));
  const fmtVnd = (x) => isNum(x) ? fmtInt(x) + ' ₫' : '–';
  function fmtRange(r) {
    if (!r) return 'chưa có giá gói';
    const [lo, hi] = r;
    const [div, unit] = hi >= 1e9 ? [1e9, ' tỷ'] : hi >= 1e6 ? [1e6, ' tr'] : [1, ''];
    const f = (x) => div > 1 ? nf1.format(x / div) : fmtInt(x);
    return Math.round(lo) === Math.round(hi) ? `${f(lo)}${unit} ₫` : `${f(lo)}–${f(hi)}${unit} ₫`;
  }
  const parseTs = (s) => s ? new Date(s.replace(' ', 'T')) : null;
  const pad = (n) => String(n).padStart(2, '0');
  function fmtTs(s, withDate = true) {
    const d = parseTs(s); if (!d) return '–';
    return `${pad(d.getHours())}:${pad(d.getMinutes())}` + (withDate ? ` ${pad(d.getDate())}/${pad(d.getMonth() + 1)}` : '');
  }
  const fmtHour = (s) => { const d = parseTs(s); return d ? `${d.getHours()}h ${pad(d.getDate())}/${pad(d.getMonth() + 1)}` : ''; };
  const fmtDay = (s) => { const d = parseTs(s); return d ? `${pad(d.getDate())}/${pad(d.getMonth() + 1)}` : ''; };
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const series = (i) => css(`--series-${(i % 8) + 1}`);
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

  async function api(path, opts) {
    const r = await fetch(path, opts);
    if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
    return r.json();
  }

  function alertBox(kind, html) {
    const icon = kind === 'danger' ? 'i-alert' : 'i-info';
    return `<div class="alert alert-${kind}"><svg class="ic"><use href="#${icon}"/></svg><div>${html}</div></div>`;
  }

  // ------------------------------------------------------------------ bảng có sắp xếp
  function renderTable(table, cols, rows, opts = {}) {
    const state = table._sort || { key: null, dir: 1 };
    let data = rows.slice();
    if (state.key) {
      data.sort((a, b) => {
        const x = a[state.key], y = b[state.key];
        if (!isNum(x) && typeof x !== 'string') return 1;
        if (!isNum(y) && typeof y !== 'string') return -1;
        return (typeof x === 'string' ? x.localeCompare(y, 'vi') : x - y) * state.dir;
      });
    }
    const head = cols.map((c) => {
      const cls = [c.num ? 'num' : '', state.key === c.key ? (state.dir > 0 ? 'sorted-asc' : 'sorted-desc') : ''].join(' ');
      return `<th class="${cls}" data-sort="${c.key}" title="${esc(c.title || '')}">${esc(c.label)}</th>`;
    }).join('');
    const body = data.map((r, i) => {
      const rc = opts.rowClass ? opts.rowClass(r, i, !!state.key) : '';
      return `<tr class="${rc}">` + cols.map((c) => {
        const v = c.fmt ? c.fmt(r[c.key], r) : esc(r[c.key]);
        const cc = [c.num ? 'num' : '', c.cls ? c.cls(r[c.key], r) : ''].join(' ');
        return `<td class="${cc}">${v}</td>`;
      }).join('') + '</tr>';
    }).join('');
    table.innerHTML = `<thead><tr>${head}</tr></thead><tbody>${body || `<tr><td colspan="${cols.length}" class="muted">Không có dữ liệu.</td></tr>`}</tbody>`;
    $$('th', table).forEach((th) => th.addEventListener('click', () => {
      const k = th.dataset.sort;
      table._sort = state.key === k ? (state.dir === 1 ? { key: k, dir: -1 } : { key: null, dir: 1 }) : { key: k, dir: 1 };
      renderTable(table, cols, rows, opts);
    }));
  }

  // ------------------------------------------------------------------ biểu đồ
  function chartDefaults() {
    Chart.defaults.font.family = css('--font') || 'system-ui';
    Chart.defaults.color = css('--text-secondary');
    Chart.defaults.borderColor = css('--border');
  }
  function drawChart(id, config) {
    if (S.charts[id]) S.charts[id].destroy();
    const el = document.getElementById(id);
    if (!el) return;
    config.options = Object.assign({ responsive: true, maintainAspectRatio: false, animation: false }, config.options || {});
    S.charts[id] = new Chart(el, config);
  }
  const fade = (hex, a = '66') => hex.length === 7 ? hex + a : hex;
  const yNum = { ticks: { callback: (v) => fmtInt(v) }, grid: { color: () => css('--border') } };

  // ------------------------------------------------------------------ meta + navbar
  async function loadMeta() {
    S.meta = await api('/api/meta');
    const m = S.meta;
    const order = [...NAV_ORDER.filter((id) => m.categories.some((c) => c.id === id)),
      ...m.categories.map((c) => c.id).filter((id) => !NAV_ORDER.includes(id))];
    $('#navbar').innerHTML = order.map((id) => {
      const c = m.categories.find((x) => x.id === id);
      return `<button class="nav-link" data-cat="${id}" type="button">${esc(NAV[id] || c.label)}</button>`;
    }).join('');
    $$('#navbar .nav-link').forEach((b) => b.addEventListener('click', () => selectCat(b.dataset.cat)));
    if (!$('#lookback').value) $('#lookback').value = store('lsx-lookback') || m.lookback_default;
    if (!$('#calcMargin').value) $('#calcMargin').value = m.margin_default;
    let pk = null;
    try { pk = JSON.parse(store('lsx-packages') || 'null'); } catch (e) { pk = null; }
    S.packages = Array.isArray(pk) ? pk : m.packages;
    $('#calcMode').options[0].textContent = `Vào / giữ Top ${m.top_n}`;
    renderPackages();
    renderHeaderMeta();
    syncWinInputs();
    syncSeriesInputs();
    const wanted = new URLSearchParams(location.search).get('cat') || store('lsx-cat');
    return order.includes(wanted) ? wanted : order[0];
  }

  function renderHeaderMeta() {
    const m = S.meta; if (!m) return;
    const left = (parseTs(m.event_end) - new Date()) / 3600e3;
    const leftTxt = left > 0 ? `còn ${Math.floor(left / 24)} ngày ${Math.floor(left % 24)} giờ` : 'đã đóng cổng';
    $('#headerMeta').innerHTML = `Snapshot mới nhất: ${m.last_snapshot ? fmtTs(m.last_snapshot) : 'chưa có'}<br>${leftTxt}`;
    $('#eventInfo').textContent = `Cổng mở ${fmtTs(m.event_start)}/${parseTs(m.event_start).getFullYear()} · đóng ${fmtTs(m.event_end)}/${parseTs(m.event_end).getFullYear()} · ${leftTxt} · dữ liệu cập nhật mỗi ${fmtInterval(m.interval_seconds)}`;
  }

  function selectCat(cat) {
    S.cat = cat; store('lsx-cat', cat);
    const url = new URL(location.href); url.searchParams.set('cat', cat); history.replaceState(null, '', url);
    $$('#navbar .nav-link').forEach((b) => b.classList.toggle('active', b.dataset.cat === cat));
    const c = S.meta.categories.find((x) => x.id === cat);
    $('#catTitle').textContent = c.label;
    document.title = `${NAV[cat] || c.label} · LSX 2026`;
    S.series = null;
    loadCategory();
  }

  // ------------------------------------------------------------------ hạng mục
  const lookback = () => Math.max(1, Math.min(72, parseInt($('#lookback').value, 10) || 6));
  // Cột "Tăng trong W": mặc định do admin đặt, người xem có thể đổi riêng (lưu trên trình duyệt)
  function gainWin() {
    const m = S.meta, own = Number(store('lsx-win'));
    const v = own || m.gain_window_seconds;
    return Math.max(m.win_min, Math.min(m.win_max, v));
  }
  function syncWinInputs() { setDur($('#winValue'), $('#winUnit'), gainWin()); $('#winReset').hidden = !store('lsx-win'); }
  // Tab Theo giờ / ngày
  const BUCKET_PRESETS = [30, 300, 900, 3600, 6 * 3600, 86400];
  const bucketSec = () => Number(store('lsx-bucket')) || 3600;
  const spanSec = () => Number(store('lsx-span')) || 0;
  function syncSeriesInputs() {
    setDur($('#bucketValue'), $('#bucketUnit'), bucketSec());
    const sp = spanSec();
    if (sp) setDur($('#spanValue'), $('#spanUnit'), sp); else { $('#spanValue').value = ''; $('#spanUnit').value = '3600'; }
    $('#bucketPresets').innerHTML = BUCKET_PRESETS.map((x) => `<button type="button" class="chip ${x === bucketSec() ? 'on' : ''}" data-s="${x}">${fmtDur(x)}</button>`).join('');
    $$('#bucketPresets .chip').forEach((b) => b.addEventListener('click', () => { store('lsx-bucket', b.dataset.s); syncSeriesInputs(); loadSeries(); }));
  }
  function fmtBucket(s, sec) {
    const d = parseTs(s); if (!d) return '';
    const day = `${pad(d.getDate())}/${pad(d.getMonth() + 1)}`;
    if (sec >= 86400) return day;
    if (sec >= 3600 && sec % 3600 === 0) return `${d.getHours()}h ${day}`;
    if (sec >= 60) return `${pad(d.getHours())}:${pad(d.getMinutes())} ${day}`;
    return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  }

  async function loadCategory() {
    const cat = S.cat;
    const base = store(`lsx-base-${cat}`) || '';
    const q = new URLSearchParams({ lookback: lookback(), base, win: gainWin(), packages: JSON.stringify(S.packages) });
    if (store(`lsx-all-${cat}`)) q.set('limit', '0');
    try {
      const d = await api(`/api/category/${cat}?${q}`);
      if (cat !== S.cat) return;
      S.data = d;
      renderAlerts();
      if (d.empty) { clearPanels(); return; }
      store(`lsx-base-${cat}`, d.base.candidate_id);
      renderLimitBar(); renderBaseSelect(); renderCompare(); renderRanking(); renderSummary(); renderCalcSelects();
      if (S.tab === 'charts') loadSeries();
      if (S.tab === 'calc') runCalc();
      if (S.tab === 'status') loadStatus();
    } catch (e) {
      $('#alerts').innerHTML = alertBox('danger', `Không tải được dữ liệu: ${esc(e.message)}`);
    }
  }

  function renderAlerts() {
    const out = [];
    if (S.meta.store_error) out.push(alertBox('danger', `<b>Lỗi kho dữ liệu:</b> ${esc(S.meta.store_error)}`));
    if (S.data && S.data.empty) {
      out.push(S.data.error
        ? alertBox('danger', `Không lấy được danh sách nghệ sĩ từ trang bình chọn: ${esc(S.data.error)}`)
        : alertBox('info', 'Chưa có dữ liệu cho hạng mục này.'));
    }
    if (S.data && S.data.preview) {
      out.push(alertBox('info', `<b>Cổng chưa mở.</b> Danh sách nghệ sĩ lấy trực tiếp từ trang bình chọn lúc ${fmtTs(S.data.preview)} `
        + `(danh sách làm mới mỗi 5 phút), số vote hiện đều là 0. Từ ${fmtTs(S.meta.event_start)} hệ thống tự lưu số vote mỗi ${fmtInterval(S.meta.interval_seconds)} vào sheet và hiển thị tại đây.`));
    }
    $('#alerts').innerHTML = out.join('');
  }

  function clearPanels() {
    $('#limitBar').hidden = true;
    ['#baseStats', '#catStats', '#baseTopNote', '#compareNote', '#rankNote', '#catStatsNote', '#compareLegend'].forEach((s) => { $(s).innerHTML = ''; });
    ['#compareTable', '#rankTable', '#summaryTable'].forEach((s) => { $(s).innerHTML = ''; });
    $('#baseSelect').innerHTML = '';
    Object.keys(S.charts).forEach((k) => { S.charts[k].destroy(); delete S.charts[k]; });
  }

  // Hạng mục đông nghệ sĩ: mặc định chỉ hiện Top N (vẫn theo dõi đủ), người xem bấm để hiện hết
  function renderLimitBar() {
    const d = S.data, bar = $('#limitBar');
    if (!d.limit_default || d.total_count <= d.limit_default) { bar.hidden = true; return; }
    bar.hidden = false;
    const all = !d.limit;
    const msg = all
      ? `Đang hiện đủ <b>${d.total_count}</b> nghệ sĩ.`
      : `Đang hiện <b>Top ${d.limit}</b> / ${d.total_count} nghệ sĩ`
        + (d.shown_count > d.limit ? ' (kèm nghệ sĩ làm mốc)' : '')
        + `; tổng cộng và thứ hạng vẫn tính trên đủ ${d.total_count} người.`;
    const btn = all ? `Chỉ hiện Top ${d.limit_default}` : `Hiện đủ ${d.total_count} nghệ sĩ`;
    bar.innerHTML = `<span>${msg}</span><button type="button" class="btn btn-outline btn-sm" id="limitToggle">${btn}</button>`;
    $('#limitToggle').addEventListener('click', () => { store(`lsx-all-${S.cat}`, all ? null : '1'); loadCategory(); });
  }

  function renderBaseSelect() {
    const d = S.data;
    $('#baseSelect').innerHTML = d.roster.map((r) =>
      `<option value="${esc(r.candidate_id)}" ${r.candidate_id === d.base.candidate_id ? 'selected' : ''}>${esc(r.rank_api)}. ${esc(r.name)}</option>`).join('');
  }

  function stat(label, value, sub = '') {
    return `<div class="stat"><div class="stat-label">${esc(label)}</div><div class="stat-value">${value}</div>${sub ? `<div class="stat-sub">${sub}</div>` : ''}</div>`;
  }

  function renderCompare() {
    const d = S.data, b = d.base, name = b.name, top = S.meta.top_n;
    $('#tabCompare').textContent = `So sánh với ${name}`;
    $('#compareTitle').textContent = `Khoảng cách giữa ${name} và các nghệ sĩ khác`;
    $('#baseStats').innerHTML = [
      stat(`Hạng của ${name}`, fmtInt(b.rank)),
      stat('Tổng vote', fmtInt(b.votes)),
      stat('Cách Top 1', b.position === 0 ? 'Đang Top 1' : fmtInt(b.gap_top1), b.position === 0 ? '' : `${esc(d.compare[0].name)} hơn ${esc(name)}`),
      stat('Cách người ngay trên', b.above ? fmtInt(b.above.gap) : '–', b.above ? esc(b.above.name) : ''),
      stat('Hơn người ngay dưới', b.below ? fmtInt(b.below.gap) : '–', b.below ? esc(b.below.name) : ''),
    ].join('');
    $('#baseTopNote').innerHTML = (b.top_gap === null || d.preview) ? '' : (b.top_gap >= 0
      ? `${esc(name)} đang trong Top ${top}, hơn hạng ${top + 1} <b>${fmtInt(b.top_gap)}</b> vote.`
      : `${esc(name)} còn thiếu <b>${fmtInt(-b.top_gap)}</b> vote để vượt hạng ${top}.`);
    const gw = d.gain_window, winTxt = fmtDur(gw.requested);
    renderTable($('#compareTable'), [
      { key: 'rank_api', label: 'Hạng', num: true, fmt: fmtInt },
      { key: 'name', label: 'Nghệ sĩ' },
      { key: 'votes', label: 'Tổng vote', num: true, fmt: fmtInt },
      { key: 'diff', label: `Chênh lệch với ${name}`, num: true, fmt: fmtDiff, cls: diffCls },
      { key: 'gain_w', label: `Tăng trong ${winTxt}`, num: true, fmt: fmtGain, cls: gainCls, title: `Số vote tăng trong ${winTxt} gần nhất` },
      { key: 'rate_s', label: 'Tốc độ (vote/giây)', num: true, fmt: fmt2, title: `= vote tăng / số giây, trong ${winTxt} gần nhất` },
      { key: 'diff_change_1h', label: 'Thay đổi 1h', num: true, fmt: fmtDiff, cls: diffCls, title: '> 0: người đó vừa kéo khoảng cách về phía mình' },
      { key: 'catch_up_h', label: 'Bắt kịp sau', num: true, fmt: (v) => isNum(v) ? `${fmt1(v)} giờ` : '' },
      { key: 'in_time', label: 'Kịp trước khi đóng cổng', fmt: (v) => v === 'kịp' ? '<span class="badge badge-warn">kịp</span>' : v ? `<span class="muted">${esc(v)}</span>` : '' },
    ], d.compare, { rowClass: (r) => r.is_base ? 'is-base' : '' });
    $('#compareNote').textContent = `Chênh lệch > 0: người đó đang hơn ${name}; < 0: đang kém ${name}. ` + winNote(gw)
      + `Bắt kịp sau: nếu khoảng cách đang bị thu hẹp thì sau bao nhiêu giờ hai bên bằng nhau, theo tốc độ ${lookback()} giờ gần nhất `
      + `(còn ${fmt1(d.hours_left)} giờ đến khi đóng cổng).`;

    const rows = d.compare;
    const colors = rows.map((r) => r.is_base ? css('--text-secondary') : r.diff > 0 ? css('--success') : css('--danger'));
    $('#compareLegend').innerHTML = `<span><i class="swatch" style="background:${series(0)}"></i>Đứng trên ${esc(name)}</span>`
      + `<span><i class="swatch" style="background:${series(1)}"></i>Đứng dưới ${esc(name)}</span>`;
    $('#compareChart').parentElement.style.height = `${Math.max(220, rows.length * 22 + 60)}px`;
    drawChart('compareChart', {
      type: 'bar',
      data: { labels: rows.map((r) => r.name), datasets: [{ data: rows.map((r) => r.diff), backgroundColor: colors, borderRadius: 4, barPercentage: 0.8 }] },
      options: {
        indexAxis: 'y',
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmtSigned(c.raw)} vote so với ${name} (tổng ${fmtInt(rows[c.dataIndex].votes)})` } } },
        scales: { x: { ...yNum, title: { display: true, text: `Chênh lệch vote so với ${name}` } }, y: { grid: { display: false }, ticks: { autoSkip: false } } },
      },
    });
  }

  // Ghi chú khi khoảng đo thực tế khác khoảng đã chọn (dữ liệu chỉ có mỗi chu kỳ thu thập 1 lần)
  function winNote(gw) {
    if (!gw || !isNum(gw.actual) || S.data.preview) return '';
    if (Math.abs(gw.actual - gw.requested) <= Math.max(5, gw.requested * 0.1)) return '';
    return gw.actual > gw.requested
      ? `Cột “Tăng trong ${fmtDur(gw.requested)}”: hệ thống lấy số mỗi ${fmtDur(S.meta.interval_seconds)} nên khoảng ngắn nhất đo được là ~${fmtDur(gw.actual)}; số đang hiển thị là vote tăng trong ~${fmtDur(gw.actual)}. `
      : `Cột “Tăng trong ${fmtDur(gw.requested)}”: mới có ~${fmtDur(gw.actual)} dữ liệu nên đang tính trên khoảng đó. `;
  }

  function renderRanking() {
    const d = S.data, m = d.metrics, top = S.meta.top_n;
    $('#catStats').innerHTML = [
      stat('Tổng vote hạng mục', fmtInt(m.total)),
      stat('Tăng 1 giờ qua', fmtInt(m.gain_1h)),
      stat('Tăng 24 giờ qua', fmtInt(m.gain_24h)),
      stat('24 giờ qua quy ra tiền', fmtRange(m.vnd_24h), 'giá trị ước tính'),
    ].join('');
    $('#catStatsNote').textContent = isNum(m.window_24h) && m.window_24h < 23.5
      ? `Mới có ${fmt1(m.window_24h)} giờ dữ liệu, nên số "24 giờ" đang tính trên ${fmt1(m.window_24h)} giờ.` : '';
    const lb = d.leaderboard.map((r, i) => ({ ...r, pos: i }));
    renderTable($('#rankTable'), [
      { key: 'rank_api', label: 'Hạng', num: true, fmt: fmtInt },
      { key: 'name', label: 'Nghệ sĩ' },
      { key: 'votes', label: 'Tổng vote', num: true, fmt: fmtInt },
      { key: 'gap_above', label: 'Cách hạng trên', num: true, fmt: fmtInt },
      { key: 'top_gap', label: `So với mốc Top ${top}`, num: true, fmt: fmtDiff, cls: diffCls },
      { key: 'gain_1h', label: 'Tăng 1h', num: true, fmt: fmtInt },
      { key: 'gain_24h', label: 'Tăng 24h', num: true, fmt: fmtInt },
      { key: 'gain_w', label: `Tăng trong ${fmtDur(d.gain_window.requested)}`, num: true, fmt: fmtGain, cls: gainCls },
      { key: 'rate_s', label: 'Tốc độ (vote/giây)', num: true, fmt: fmt2 },
      { key: 'pos', label: '', fmt: (v) => v < top ? `<span class="badge">Top ${top}</span>` : '' },
    ], lb, { rowClass: (r, i, sorted) => [r.candidate_id === d.base.candidate_id ? 'is-base' : '', !sorted && i === top - 1 ? 'top-line' : ''].join(' ') });
    $('#rankNote').textContent = winNote(d.gain_window) + `Đường nét đứt = mốc Top ${top}. Cột "So với mốc Top ${top}": số dương = đang hơn hạng ${top + 1} bao nhiêu vote; `
      + `số âm = còn thiếu bao nhiêu vote để vượt hạng ${top} hiện tại (chưa tính đối thủ tăng thêm, xem Máy tính chi phí).`;
  }

  function renderSummary() {
    const d = S.data;
    const cols = [
      { key: 'name', label: 'Nghệ sĩ' },
      { key: 'votes', label: 'Tổng vote', num: true, fmt: fmtInt },
      { key: 'gain_total', label: 'Tăng từ khi theo dõi', num: true, fmt: fmtInt },
      { key: 'hours_tracked', label: 'Số giờ theo dõi', num: true, fmt: fmt1 },
      { key: 'avg_h', label: 'TB 1 giờ', num: true, fmt: fmt1 },
      { key: 'avg_day', label: 'TB 1 ngày', num: true, fmt: fmtInt },
      { key: 'peak_hour', label: 'Giờ cao điểm', fmt: (v) => v ? fmtHour(v) : '–' },
      { key: 'peak_votes', label: 'Vote giờ cao điểm', num: true, fmt: fmtInt },
    ];
    if (d.vote_price_range) {
      cols.push({ key: 'vnd_day_low', label: 'TB/ngày ra tiền (thấp)', num: true, fmt: fmtVnd, title: 'giá trị ước tính' });
      cols.push({ key: 'vnd_day_high', label: 'TB/ngày ra tiền (cao)', num: true, fmt: fmtVnd, title: 'giá trị ước tính' });
    }
    renderTable($('#summaryTable'), cols, d.summary, { rowClass: (r) => r.candidate_id === d.base.candidate_id ? 'is-base' : '' });
  }

  // ------------------------------------------------------------------ theo giờ / ngày
  function pickedIds() {
    const d = S.data;
    if (!S.picked[S.cat]) {
      const ids = [d.base.candidate_id, ...d.roster.map((r) => r.candidate_id)];
      S.picked[S.cat] = [...new Set(ids)].slice(0, 5);
    }
    return S.picked[S.cat];
  }

  async function loadSeries() {
    if (!S.data || S.data.empty) return;
    const cat = S.cat;
    const q = new URLSearchParams({ ids: pickedIds().join(','), bucket: bucketSec(), span: spanSec() });
    const s = await api(`/api/category/${cat}/series?${q}`);
    if (cat !== S.cat) return;
    S.series = s;
    renderSeries();
  }

  function renderSeries() {
    const s = S.series; if (!s) return;
    const okColor = series(0);
    const alerts = [];
    if (s.error) alerts.push(alertBox('info', esc(s.error)));
    if (s.bucket_clamped) alerts.push(alertBox('info', `Hệ thống lấy số mỗi ${fmtDur(S.meta.interval_seconds)}, nên không gộp nhỏ hơn được: đang gộp mỗi <b>${fmtDur(s.bucket_seconds)}</b>.`));
    $('#seriesAlert').innerHTML = alerts.join('');
    if (s.error) return;
    const bs = s.bucket_seconds, bt = fmtDur(bs), rows = s.buckets;
    $('#bucketTitle').textContent = `Toàn hạng mục: vote tăng mỗi ${bt}` + (s.span_seconds ? ` · ${fmtDur(s.span_seconds)} gần nhất` : '');
    $('#artistModeDelta').textContent = `Vote tăng mỗi ${bt}`;
    drawChart('hourlyChart', {
      type: 'bar',
      data: {
        labels: rows.map((r) => fmtBucket(r.bucket, bs)),
        datasets: [{ data: rows.map((r) => r.delta), borderRadius: rows.length > 200 ? 0 : 4,
          backgroundColor: rows.map((r) => r.status === 'đủ dữ liệu' ? okColor : fade(okColor)) }],
      },
      options: {
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmtInt(c.raw)} vote · ${rows[c.dataIndex].status}` } } },
        scales: { y: yNum, x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 14 } } },
      },
    });
    const none = rows.filter((r) => r.status === 'không có dữ liệu').length;
    $('#hourlyNote').innerHTML = `Mỗi cột = vote tăng trong ${bt}. Cột mờ = khoảng chưa trọn hoặc có khoảng mất dữ liệu (vote của khoảng mất được dồn vào khoảng có snapshot kế tiếp). `
      + (none ? `<b>${none} khoảng không có dữ liệu</b> (để trống, không tính là 0).` : '');
    drawChart('dailyChart', {
      type: 'bar',
      data: { labels: s.daily.map((r) => fmtDay(r.bucket)),
        datasets: [{ data: s.daily.map((r) => r.delta), borderRadius: 4,
          backgroundColor: s.daily.map((r) => r.status === 'đủ dữ liệu' ? okColor : fade(okColor)) }] },
      options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `${fmtInt(c.raw)} vote · ${s.daily[c.dataIndex].status}` } } },
        scales: { y: yNum, x: { grid: { display: false } } } },
    });
    drawChart('profileChart', {
      type: 'bar',
      data: { labels: s.profile.map((r) => `${r.hour}h`), datasets: [{ data: s.profile.map((r) => r.avg), backgroundColor: okColor, borderRadius: 4 }] },
      options: { plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => `TB ${fmtInt(c.raw)} vote/giờ (${s.profile[c.dataIndex].days} ngày)` } } },
        scales: { y: yNum, x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true } } } },
    });
    renderArtistPicker();
    renderArtistChart();
  }

  function renderArtistPicker() {
    const ids = pickedIds();
    $('#artistPicker').innerHTML = S.data.roster.map((r) => {
      const i = ids.indexOf(r.candidate_id);
      const dot = i >= 0 ? `<i class="swatch" style="background:${series(i)}"></i>` : '';
      return `<button type="button" class="chip ${i >= 0 ? 'on' : ''}" data-id="${esc(r.candidate_id)}">${dot}${esc(r.name)}</button>`;
    }).join('');
    $$('#artistPicker .chip').forEach((b) => b.addEventListener('click', () => {
      const id = b.dataset.id, cur = pickedIds();
      if (cur.includes(id)) S.picked[S.cat] = cur.filter((x) => x !== id);
      else if (cur.length < 8) S.picked[S.cat] = [...cur, id];
      loadSeries();
    }));
  }

  function renderArtistChart() {
    const s = S.series, ids = pickedIds();
    const total = S.artistMode === 'total';
    const rows = total ? (s.artist_total || []) : (s.artist_hourly || []);
    const labels = [...new Set(rows.map((r) => r.bucket))].sort();
    const datasets = ids.map((id, i) => {
      const by = {};
      let name = id;
      rows.filter((r) => r.candidate_id === id).forEach((r) => {
        name = r.name;
        by[r.bucket] = total ? r.votes : (r.status === 'không có dữ liệu' ? null : r.delta);
      });
      return { label: name, data: labels.map((l) => (l in by ? by[l] : null)), borderColor: series(i), backgroundColor: series(i),
        borderWidth: 2, pointRadius: total ? 0 : 3, spanGaps: false, tension: 0 };
    });
    const bs = s.bucket_seconds, bt = fmtDur(bs);
    drawChart('artistChart', {
      type: 'line',
      data: { labels: labels.map((l) => fmtBucket(l, bs)), datasets },
      options: {
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { position: 'top', labels: { boxWidth: 10, boxHeight: 10 } },
          tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtInt(c.raw)}` } } },
        scales: { y: { ...yNum, title: { display: true, text: total ? `Tổng vote (cuối mỗi ${bt})` : `Vote tăng mỗi ${bt}` } },
          x: { grid: { display: false }, ticks: { maxRotation: 0, autoSkip: true, maxTicksLimit: 12 } } },
      },
    });
  }

  // ------------------------------------------------------------------ máy tính chi phí
  function renderPackages() {
    const rows = S.packages.map((p, i) => `<tr>
      <td><input data-i="${i}" data-k="name" value="${esc(p.name)}" aria-label="Tên gói"></td>
      <td><input data-i="${i}" data-k="votes" type="number" min="1" value="${esc(p.votes)}" aria-label="Số vote"></td>
      <td><input data-i="${i}" data-k="price" type="number" min="0" step="1000" value="${esc(p.price)}" aria-label="Giá"></td>
      <td><button class="btn btn-outline btn-sm" data-del="${i}" type="button">Xoá</button></td></tr>`).join('');
    $('#pkgTable').innerHTML = `<thead><tr><th>Tên gói</th><th>Số vote</th><th>Giá (VND)</th><th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="4" class="muted">Chưa có gói nào. Bấm “+ Thêm gói”.</td></tr>'}</tbody>`;
    $$('#pkgTable input').forEach((el) => el.addEventListener('change', () => {
      const p = S.packages[+el.dataset.i];
      p[el.dataset.k] = el.dataset.k === 'name' ? el.value : Number(el.value);
      savePackages();
    }));
    $$('#pkgTable [data-del]').forEach((el) => el.addEventListener('click', () => {
      S.packages.splice(+el.dataset.del, 1); savePackages(); renderPackages();
    }));
  }
  function savePackages() {
    store('lsx-packages', JSON.stringify(S.packages));
    loadCategory();
  }

  function renderCalcSelects() {
    const d = S.data;
    const opts = (sel) => d.roster.map((r) => `<option value="${esc(r.candidate_id)}" ${r.candidate_id === sel ? 'selected' : ''}>${esc(r.rank_api)}. ${esc(r.name)}</option>`).join('');
    const me = $('#calcMe').dataset.cat === S.cat && $('#calcMe').value ? $('#calcMe').value : d.base.candidate_id;
    $('#calcMe').innerHTML = opts(me); $('#calcMe').dataset.cat = S.cat;
    const rival = $('#calcRival').dataset.cat === S.cat ? $('#calcRival').value : d.roster[0].candidate_id;
    $('#calcRival').innerHTML = opts(rival); $('#calcRival').dataset.cat = S.cat;
    if (!$('#calcHours').dataset.touched) $('#calcHours').value = (Math.round(d.hours_left * 10) / 10).toString();
  }

  async function runCalc() {
    if (!S.data || S.data.empty) return;
    const mode = $('#calcMode').value;
    $('#calcRivalField').hidden = mode !== 'pass';
    const body = {
      cat: S.cat, me: $('#calcMe').value, mode, rival: mode === 'pass' ? $('#calcRival').value : null,
      lookback: lookback(), hours_left: Number($('#calcHours').value) || 0,
      include_own: $('#calcOwn').checked, margin: Number($('#calcMargin').value) || 0, packages: S.packages,
    };
    if (mode === 'pass' && body.me === body.rival) {
      $('#calcResult').innerHTML = alertBox('info', 'Hãy chọn một nghệ sĩ khác để vượt.'); return;
    }
    try {
      const r = await api('/api/calc', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      let combo;
      if (!r.combo_safe) combo = alertBox('info', 'Chưa có bảng giá gói vote. Thêm gói ở bảng phía trên (hoặc trong config.yaml) để tính tiền.');
      else if (r.need_safe === 0) combo = alertBox('success', 'Theo dự báo hiện tại, không cần mua thêm.');
      else combo = alertBox('success', `Tổ hợp gói rẻ nhất cho ${fmtInt(r.need_safe)} vote: `
        + Object.entries(r.combo_safe.items).map(([n, c]) => `${esc(n)} × ${fmtInt(c)}`).join(', ')
        + ` → <b>${fmtVnd(r.combo_safe.cost)}</b> (được ${fmtInt(r.combo_safe.votes)} vote).`
        + (r.combo_now ? `<br><span class="muted">Nếu chỉ cần vượt ngay bây giờ (${fmtInt(r.need_now)} vote): ${fmtVnd(r.combo_now.cost)}.</span>` : ''));
      $('#calcResult').innerHTML = `<div class="stats">
          ${stat('Cần thêm nếu đóng cổng ngay', fmtInt(r.need_now))}
          ${stat('Cần thêm đến hạn (có tính tốc độ đối thủ)', fmtInt(r.need_deadline))}
          ${stat(`Kèm dự phòng ${fmtInt(body.margin)}%`, fmtInt(r.need_safe))}
        </div>
        <ul>
          <li><b>${esc(r.me_name)}</b>: ${fmtInt(r.me_votes)} vote, tốc độ ${fmt1(r.me_rate)} vote/giờ → dự kiến ${fmtInt(r.my_final)} lúc đóng cổng${body.include_own ? '' : ' (không tính tăng tự nhiên)'}.</li>
          <li><b>Mốc cần vượt: ${esc(r.target_name)}</b>: hiện ${fmtInt(r.target_now)}, tốc độ ${fmt1(r.target_rate)} vote/giờ → dự kiến ${fmtInt(r.target_final)} sau ${fmt1(body.hours_left)} giờ.</li>
          <li>Tốc độ tính trên ${lookback()} giờ gần nhất. Đây là dự báo tuyến tính; đối thủ có thể tăng đột biến vào giờ chót.</li>
        </ul><div style="margin-top:12px">${combo}</div>`;
    } catch (e) {
      $('#calcResult').innerHTML = alertBox('danger', `Lỗi tính toán: ${esc(e.message)}`);
    }
  }
  const runCalcSoon = debounce(runCalc, 300);

  // ------------------------------------------------------------------ tình trạng
  async function loadStatus() {
    const s = await api('/api/status');
    S.status = s;
    const names = Object.fromEntries(S.meta.categories.map((c) => [c.id, NAV[c.id] || c.label]));
    const stale = s.last_ok && (new Date() - parseTs(s.last_ok)) > s.interval_seconds * 3 * 1e3 && new Date() < parseTs(S.meta.event_end);
    $('#statusStats').innerHTML = [
      stat('Collector', esc(s.collector_state || 'không chạy trong tiến trình này'), s.collector_last_error ? esc(s.collector_last_error) : ''),
      stat('Lượt thành công', fmtInt(s.ok)),
      stat('Lượt lỗi (mất dữ liệu)', fmtInt(s.errors)),
      stat('Lượt thành công gần nhất', s.last_ok ? fmtTs(s.last_ok) : '–', `kho: ${esc(s.storage)} · chu kỳ ${fmtInterval(s.interval_seconds)}`),
    ].join('');
    const errs = [];
    if (s.collector_error) errs.push(alertBox('danger', `<b>Collector lỗi:</b> ${esc(s.collector_error)}`));
    if (stale) errs.push(alertBox('danger', `Collector có thể đã dừng: lượt thành công cuối lúc ${fmtTs(s.last_ok)}.`));
    const holder = $('#statusAlerts') || Object.assign(document.createElement('div'), { id: 'statusAlerts' });
    $('[data-panel="status"]').prepend(holder);
    holder.innerHTML = errs.join('');
    renderTable($('#gapTable'), [
      { key: 'category', label: 'Hạng mục', fmt: (v) => esc(names[v] || v) },
      { key: 'from', label: 'Từ', fmt: (v) => fmtTs(v) },
      { key: 'to', label: 'Đến', fmt: (v) => fmtTs(v) },
      { key: 'minutes', label: 'Số phút', num: true, fmt: fmtInt },
    ], s.gaps);
    renderTable($('#errTable'), [
      { key: 'ts', label: 'Lúc', fmt: (v) => fmtTs(v) },
      { key: 'category', label: 'Hạng mục', fmt: (v) => esc(names[v] || v) },
      { key: 'attempts', label: 'Số lần thử', num: true },
      { key: 'error', label: 'Lỗi' },
    ], s.recent_errors);
  }

  // ------------------------------------------------------------------ tab + sự kiện
  function showTab(tab) {
    S.tab = tab; store('lsx-tab', tab);
    $$('#tabs .tab').forEach((b) => b.classList.toggle('active', b.dataset.tab === tab));
    $$('.panel').forEach((p) => { p.hidden = p.dataset.panel !== tab; });
    if (!S.data || S.data.empty) return;
    if (tab === 'charts') (S.series ? renderSeries() : loadSeries());
    if (tab === 'calc') runCalc();
    if (tab === 'status') loadStatus();
    if (tab === 'compare') renderCompare();
  }

  function bind() {
    $$('#tabs .tab').forEach((b) => b.addEventListener('click', () => showTab(b.dataset.tab)));
    $('#baseSelect').addEventListener('change', (e) => {
      store(`lsx-base-${S.cat}`, e.target.value);
      $('#calcMe').value = e.target.value;
      if (S.picked[S.cat] && !S.picked[S.cat].includes(e.target.value)) S.picked[S.cat] = [e.target.value, ...S.picked[S.cat]].slice(0, 8);
      S.series = null;
      loadCategory();
    });
    $('#lookback').addEventListener('change', () => { store('lsx-lookback', lookback()); loadCategory(); });
    const onWin = debounce(() => {
      const v = getDur($('#winValue'), $('#winUnit'));
      if (!v) return;
      store('lsx-win', Math.max(S.meta.win_min, Math.min(S.meta.win_max, v)));
      $('#winReset').hidden = false;
      loadCategory();
    }, 400);
    $('#winValue').addEventListener('input', onWin);
    $('#winUnit').addEventListener('change', onWin);
    $('#winReset').addEventListener('click', () => { store('lsx-win', null); syncWinInputs(); loadCategory(); });
    const onSeries = debounce(() => {
      const b = getDur($('#bucketValue'), $('#bucketUnit'));
      if (b) store('lsx-bucket', Math.max(10, b));
      const sp = getDur($('#spanValue'), $('#spanUnit'));
      store('lsx-span', sp > 0 ? sp : null);
      $$('#bucketPresets .chip').forEach((x) => x.classList.toggle('on', Number(x.dataset.s) === bucketSec()));
      loadSeries();
    }, 400);
    ['#bucketValue', '#spanValue'].forEach((x) => $(x).addEventListener('input', onSeries));
    ['#bucketUnit', '#spanUnit'].forEach((x) => $(x).addEventListener('change', onSeries));
    ['#calcMe', '#calcMode', '#calcRival', '#calcOwn', '#calcMargin'].forEach((s) => $(s).addEventListener('change', runCalcSoon));
    $('#calcHours').addEventListener('input', () => { $('#calcHours').dataset.touched = '1'; runCalcSoon(); });
    $('#addPkg').addEventListener('click', () => { S.packages.push({ name: `Gói ${S.packages.length + 1}`, votes: 10, price: 10000 }); savePackages(); renderPackages(); });
    $$('#artistMode .chip').forEach((b) => b.addEventListener('click', () => {
      S.artistMode = b.dataset.mode;
      $$('#artistMode .chip').forEach((x) => x.classList.toggle('on', x === b));
      if (S.series) renderArtistChart();
    }));
    $('#themeToggle').addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next; store('lsx-theme', next);
      chartDefaults();
      if (S.data && !S.data.empty) { renderCompare(); if (S.series) renderSeries(); }
    });
    $('#reloadBtn').addEventListener('click', async () => {
      const btn = $('#reloadBtn'); btn.classList.add('spinning');
      try { await api('/api/reload', { method: 'POST' }); await refresh(); } finally { btn.classList.remove('spinning'); }
    });
    $('#xlsxLink').addEventListener('click', (e) => { e.currentTarget.href = `/api/export.xlsx?lookback=${lookback()}`; });
  }

  async function refresh() {
    S.meta = Object.assign(S.meta || {}, await api('/api/meta'));
    renderHeaderMeta();
    S.series = null;
    await loadCategory();
  }

  async function init() {
    chartDefaults();
    bind();
    try {
      const cat = await loadMeta();
      showTab(S.tab);
      selectCat(cat);
    } catch (e) {
      $('#alerts').innerHTML = alertBox('danger', `Không kết nối được máy chủ: ${esc(e.message)}`);
    }
    // Làm mới theo chu kỳ thu thập (15–60 giây), đọc lại sau mỗi lượt
    const tick = () => {
      const sec = (S.meta && S.meta.interval_seconds) || 60;
      setTimeout(() => { refresh().catch(() => {}).finally(tick); }, Math.min(REFRESH_MS, Math.max(10_000, sec * 1000)));
    };
    tick();
    setInterval(renderHeaderMeta, 30_000);
  }

  document.addEventListener('DOMContentLoaded', init);
})();
