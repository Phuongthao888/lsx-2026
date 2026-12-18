/* LSX 2026 – trang quản trị chu kỳ cập nhật */
(() => {
  'use strict';
  const $ = (s) => document.querySelector(s);
  const nf = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 });
  const nf1 = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 1 });
  const fmtInt = (x) => (x === null || x === undefined || Number.isNaN(x)) ? '–' : nf.format(Math.round(x));
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const PRESETS = [10, 15, 30, 60, 120, 300, 600, 900];
  let P = null;

  function fmtInterval(sec) {
    const parts = [[86400, 'ngày'], [3600, 'giờ'], [60, 'phút'], [1, 'giây']];
    const out = [];
    for (const [n, u] of parts) { if (sec >= n) { out.push(`${Math.floor(sec / n)} ${u}`); sec %= n; } if (out.length === 2) break; }
    return out.join(' ') || '0 giây';
  }
  function setDur(valEl, unitEl, sec) {
    const units = [...unitEl.options].map((o) => Number(o.value)).sort((a, b) => b - a);
    const u = units.find((x) => sec >= x && sec % x === 0) || units[units.length - 1];
    unitEl.value = String(u); valEl.value = sec / u;
  }
  const alertBox = (kind, html) => `<div class="alert alert-${kind}"><svg class="ic"><use href="#${kind === 'success' ? 'i-check' : kind === 'danger' ? 'i-alert' : 'i-info'}"/></svg><div>${html}</div></div>`;
  const LEVEL = {
    ok: '<span class="badge" style="background:var(--success-light);color:var(--success)">An toàn</span>',
    warn: '<span class="badge badge-warn">Cảnh báo</span>',
    danger: '<span class="badge" style="background:var(--danger-light);color:var(--danger)">Rủi ro cao</span>',
    block: '<span class="badge" style="background:var(--danger);color:#fff">Vượt giới hạn</span>',
    na: '<span class="muted">Không áp dụng</span>',
  };

  // Ngưỡng an toàn đang nhập (xem trước ngay khi gõ), mặc định = giá trị đã lưu
  function safeSeconds() {
    const v = Math.round((Number($('#safeValue').value) || 0) * Number($('#safeUnit').value));
    return v >= P.min_seconds ? v : P.api_safe_seconds;
  }

  function seconds() {
    return Math.round((Number($('#value').value) || 0) * Number($('#unit').value));
  }

  // Ước tính tác động của chu kỳ T (giây). Trả về [{label, value, limit, level, note}]
  function estimate(T) {
    const runsLeft = P.remaining_hours * 3600 / T;
    const rows = [];
    if (T < P.min_seconds || T > P.max_seconds) {
      rows.push({ label: 'Chu kỳ cho phép', value: fmtInterval(T), limit: `${fmtInterval(P.min_seconds)} – ${fmtInterval(P.max_seconds)}`, level: 'block',
        note: `Chu kỳ phải từ ${fmtInterval(P.min_seconds)} đến ${fmtInterval(P.max_seconds)}.` });
    }
    // 1. Quota ghi Google Sheets
    if (P.sheets) {
      const wpm = P.writes_per_run * 60 / T, q = P.write_quota_per_min;
      rows.push({ label: 'Lượt ghi Google Sheets / phút', value: nf1.format(wpm), limit: `${q} / phút`,
        level: wpm > q ? 'block' : wpm > q * 0.8 ? 'danger' : wpm > q * 0.5 ? 'warn' : 'ok',
        note: `Mỗi lượt thu thập ghi ${P.writes_per_run} request (số vote, thứ hạng, nhật ký × ${P.categories} hạng mục).` });
      // 2. Số ô của file
      const cells = P.cells_now + P.cells_per_run * runsLeft, lim = P.cell_limit;
      rows.push({ label: 'Số ô sheet dự kiến khi đóng cổng', value: fmtInt(cells), limit: `${fmtInt(lim)} ô`,
        level: cells > lim ? 'block' : cells > lim * 0.85 ? 'danger' : cells > lim * 0.6 ? 'warn' : 'ok',
        note: `Hiện ~${fmtInt(P.cells_now)} ô; mỗi lượt thêm ~${fmtInt(P.cells_per_run)} ô; còn ~${nf1.format(P.remaining_hours)} giờ ≈ ${fmtInt(runsLeft)} lượt.` });
    } else {
      rows.push({ label: 'Giới hạn Google Sheets', value: '–', limit: '–', level: 'na', note: `Đang lưu bằng ${esc(P.storage)}.` });
    }
    // 3. Thời gian mỗi lượt so với chu kỳ
    if (P.run_seconds_max !== null) {
      const r = P.run_seconds_max;
      rows.push({ label: 'Thời gian 1 lượt thu thập (chậm nhất gần đây)', value: `${nf1.format(r)} giây`, limit: `< ${fmtInt(T * 0.5)} giây`,
        level: r > T * 0.8 ? 'danger' : r > T * 0.5 ? 'warn' : 'ok',
        note: 'Nếu 1 lượt chạy gần bằng chu kỳ thì lượt sau sẽ bị trễ / dồn.' });
    }
    // 4. Request tới trang bình chọn (ngưỡng an toàn do admin đặt)
    const S = safeSeconds();
    const perHour = P.api_requests_per_run * 3600 / T;
    rows.push({ label: 'Request tới 1VOTE / giờ', value: fmtInt(perHour),
      limit: `≤ ${fmtInt(P.api_requests_per_run * 3600 / S)} (chu kỳ ≥ ${fmtInterval(S)})`,
      level: T >= S ? 'ok' : T >= S / 2 ? 'warn' : 'danger',
      note: 'Gọi dày làm tăng nguy cơ bị 1VOTE chặn IP; điều khoản của họ cấm thu thập tự động.' });
    // 5. RAM trên Render Free (512 MB)
    const mem = P.rows_in_memory + P.candidates * runsLeft;
    rows.push({ label: 'Dòng dữ liệu trong RAM khi đóng cổng', value: fmtInt(mem), limit: '~2 triệu (Render Free 512 MB)',
      level: mem > 3e6 ? 'danger' : mem > 1.5e6 ? 'warn' : 'ok',
      note: 'Quá nhiều dòng làm thống kê chậm và có thể hết RAM trên gói Free.' });
    return rows;
  }

  function recommended() {
    const cand = [P.min_seconds, safeSeconds()];
    if (P.sheets) {
      cand.push(Math.ceil(P.writes_per_run * 60 / (P.write_quota_per_min * 0.5)));
      const room = P.cell_limit * 0.6 - P.cells_now;
      cand.push(room > 0 ? Math.ceil(P.cells_per_run * P.remaining_hours * 3600 / room) : P.max_seconds);
    }
    const memRoom = 1.5e6 - P.rows_in_memory;
    cand.push(memRoom > 0 ? Math.ceil(P.candidates * P.remaining_hours * 3600 / memRoom) : P.max_seconds);
    if (P.run_seconds_max !== null) cand.push(Math.ceil(P.run_seconds_max * 2));
    return Math.min(P.max_seconds, Math.max(...cand));
  }

  function render() {
    const T = seconds();
    const rows = estimate(T);
    $('#estFor').textContent = `Chu kỳ: ${fmtInterval(T)}`;
    $('#estTable').innerHTML = '<thead><tr><th>Hạng mục kiểm tra</th><th class="num">Ước tính</th><th class="num">Giới hạn</th><th>Mức</th><th>Giải thích</th></tr></thead><tbody>'
      + rows.map((r) => `<tr><td>${esc(r.label)}</td><td class="num">${esc(r.value)}</td><td class="num">${esc(r.limit)}</td><td>${LEVEL[r.level]}</td><td class="muted">${r.note}</td></tr>`).join('')
      + '</tbody>';
    const blocked = rows.some((r) => r.level === 'block');
    const risky = rows.some((r) => r.level === 'danger');
    $('#saveBtn').disabled = blocked || T === P.interval_seconds;
    $('#saveBtn').textContent = blocked ? 'Vượt giới hạn, không lưu được' : risky ? 'Lưu (có rủi ro)' : 'Lưu chu kỳ';
    $('#recommend').innerHTML = `Khuyến nghị với dữ liệu hiện tại: chu kỳ <b>không nhỏ hơn ${fmtInterval(recommended())}</b>. `
      + `Mặc định của hệ thống: ${fmtInterval(P.default_seconds)}.`;
    document.querySelectorAll('#presets .chip').forEach((b) => b.classList.toggle('on', Number(b.dataset.s) === T));
  }

  function renderStatic() {
    const cur = P.interval_seconds;
    $('#currentStats').innerHTML = [
      ['Chu kỳ hiện tại', fmtInterval(cur)],
      ['Kho dữ liệu', P.sheets ? 'Google Sheets' : esc(P.storage)],
      ['Thời gian 1 lượt (trung vị)', P.run_seconds_median === null ? 'chưa có' : `${nf1.format(P.run_seconds_median)} giây`],
      ['Còn lại đến khi đóng cổng', `${nf1.format(P.remaining_hours)} giờ`],
    ].map(([l, v]) => `<div class="stat"><div class="stat-label">${l}</div><div class="stat-value" style="font-size:20px">${v}</div></div>`).join('');
    $('#presets').innerHTML = PRESETS.map((s) => `<button type="button" class="chip" data-s="${s}">${fmtInterval(s)}</button>`).join('');
    document.querySelectorAll('#presets .chip').forEach((b) => b.addEventListener('click', () => setInputs(Number(b.dataset.s))));
    const hist = P.history.slice().reverse();
    $('#histTable').innerHTML = '<thead><tr><th>Lúc đổi</th><th>Chu kỳ mới</th></tr></thead><tbody>'
      + (hist.length ? hist.map(([t, s]) => `<tr><td>${esc(t)}</td><td>${fmtInterval(s)}</td></tr>`).join('')
        : `<tr><td colspan="2" class="muted">Chưa đổi lần nào (đang dùng mặc định ${fmtInterval(P.default_seconds)}).</td></tr>`) + '</tbody>';
    setDur($('#winValue'), $('#winUnit'), P.gain_window_seconds);
    setDur($('#safeValue'), $('#safeUnit'), P.api_safe_seconds);
    $('#safeNote').innerHTML = `Đang lưu: <b>${fmtInterval(P.api_safe_seconds)}</b> (mặc định ${fmtInterval(P.api_safe_default)}). `
      + 'Chu kỳ ≥ ngưỡng: <b>An toàn</b>; nhỏ hơn ngưỡng: <b>Cảnh báo</b>; nhỏ hơn một nửa ngưỡng: <b>Rủi ro cao</b>. '
      + 'Ngưỡng chỉ dùng để cảnh báo, không chặn việc lưu chu kỳ.';
    $('#winNote').innerHTML = `Hiện tại: <b>${fmtInterval(P.gain_window_seconds)}</b> (mặc định hệ thống ${fmtInterval(P.gain_window_default)}). `
      + `Người xem vẫn tự đổi được trên dashboard (chỉ áp dụng cho trình duyệt của họ). `
      + `Nếu khoảng này ngắn hơn chu kỳ lấy dữ liệu (${fmtInterval(P.interval_seconds)}), số hiển thị sẽ là vote tăng giữa 2 lần lấy số gần nhất.`;
    $('#reportCard').hidden = !P.report;
    if (P.report) {
      $('#reportNote').innerHTML = `Các tab <b>${P.report.sheets.map(esc).join('</b>, <b>')}</b> dùng tên nghệ sĩ, tự cập nhật sau mỗi lượt lấy số `
        + `(1 lượt ghi). Chỉ để người làm data xem: hệ thống không đọc lại các tab này. `
        + `Lần ghi gần nhất: <b>${P.report.last_written ? esc(P.report.last_written) : 'chưa có'}</b>.`
        + (P.report.error ? `<br><span style="color:var(--danger)">Lỗi lần trước: ${esc(P.report.error)}</span>` : '');
    }
    if (!P.collector_inprocess) {
      $('#alerts').innerHTML = alertBox('info', 'Collector không chạy trong tiến trình web này (RUN_COLLECTOR=0). Chu kỳ mới vẫn được lưu; collector chạy riêng sẽ nhận trong vòng 1 phút.');
    }
  }

  function setInputs(sec) {
    if (sec % 60 === 0 && sec >= 60) { $('#value').value = sec / 60; $('#unit').value = '60'; }
    else { $('#value').value = sec; $('#unit').value = '1'; }
    render();
  }

  async function load() {
    const r = await fetch('/admin/api/settings');
    P = await r.json();
    renderStatic();
    setInputs(P.interval_seconds);
  }

  async function saveWin() {
    const W = Math.round((Number($('#winValue').value) || 0) * Number($('#winUnit').value));
    if (W < P.win_min || W > P.win_max) {
      $('#alerts').innerHTML = alertBox('danger', `Khoảng "Tăng trong" phải từ ${fmtInterval(P.win_min)} đến ${fmtInterval(P.win_max)}.`);
      return;
    }
    try {
      const r = await fetch('/admin/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ gain_window_seconds: W }) });
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || r.status);
      P = body; renderStatic(); render();
      $('#alerts').innerHTML = alertBox('success', `Đã lưu. Cột "Tăng trong" mặc định là <b>${fmtInterval(P.gain_window_seconds)}</b>.`);
    } catch (e) {
      $('#alerts').innerHTML = alertBox('danger', `Không lưu được: ${esc(e.message)}`);
    }
  }

  async function save() {
    const T = seconds();
    const btn = $('#saveBtn'); btn.disabled = true;
    try {
      const r = await fetch('/admin/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ seconds: T }) });
      const body = await r.json();
      if (!r.ok) throw new Error(body.error || r.status);
      P = body;
      renderStatic(); setInputs(P.interval_seconds);
      $('#alerts').innerHTML = alertBox('success', `Đã lưu. Hệ thống sẽ lấy dữ liệu mỗi <b>${fmtInterval(P.interval_seconds)}</b>, áp dụng ngay.`);
    } catch (e) {
      $('#alerts').innerHTML = alertBox('danger', `Không lưu được: ${esc(e.message)}`);
      render();
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    $('#value').addEventListener('input', render);
    $('#unit').addEventListener('change', render);
    $('#saveBtn').addEventListener('click', save);
    $('#winSave').addEventListener('click', saveWin);
    $('#safeValue').addEventListener('input', render);
    $('#safeUnit').addEventListener('change', render);
    $('#safeSave').addEventListener('click', async () => {
      const v = Math.round((Number($('#safeValue').value) || 0) * Number($('#safeUnit').value));
      try {
        const r = await fetch('/admin/api/settings', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ api_safe_seconds: v }) });
        const body = await r.json();
        if (!r.ok) throw new Error(body.error || r.status);
        P = body; renderStatic(); render();
        $('#alerts').innerHTML = alertBox('success', `Đã lưu ngưỡng an toàn gọi 1VOTE: <b>${fmtInterval(P.api_safe_seconds)}</b>.`);
      } catch (e) {
        $('#alerts').innerHTML = alertBox('danger', `Không lưu được: ${esc(e.message)}`);
      }
    });
    $('#reportBtn').addEventListener('click', async () => {
      const btn = $('#reportBtn'); btn.disabled = true; btn.textContent = 'Đang cập nhật…';
      try {
        const r = await fetch('/admin/api/report', { method: 'POST' });
        const body = await r.json();
        if (!r.ok) throw new Error(body.error || r.status);
        P = body; renderStatic(); render();
        $('#alerts').innerHTML = P.report.error ? alertBox('danger', `Không ghi được: ${esc(P.report.error)}`)
          : alertBox('success', 'Đã cập nhật các tab báo cáo.');
      } catch (e) {
        $('#alerts').innerHTML = alertBox('danger', `Không cập nhật được: ${esc(e.message)}`);
      } finally { btn.disabled = false; btn.textContent = 'Cập nhật báo cáo ngay'; }
    });
    $('#themeToggle').addEventListener('click', () => {
      const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      try { localStorage.setItem('lsx-theme', next); } catch (e) { /* bỏ qua */ }
    });
    load().catch((e) => { $('#alerts').innerHTML = alertBox('danger', `Không tải được cài đặt: ${esc(e.message)}`); });
  });
})();
