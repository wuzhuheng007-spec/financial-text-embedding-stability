// Page acceptance of the QQQ two-year panel without a browser session: runs the exact JS file the live site serves
// (manifest entry core/qqq_bear_history.js -> hashed file) on the live sidecar copy in a vm with a minimal DOM, drives
// the real controls (grouping buttons, window select, selected-period select, hit targets) and checks four items:
//   A 2026-11-16: share and its denominator label;  B 2024-12-30: the line breaks and a gap mark is drawn;
//   C 2025-01-06: "较上周" is empty;                 D monthly view after switching: method / data version.
// Writes accept.json (checks + input hashes) and three self-contained HTML snapshots for a headless screenshot.
//   node page_accept.cjs JS SIDECAR CSS OUTDIR
const fs = require('fs'), path = require('path'), vm = require('vm'), crypto = require('crypto');
const [JS, SIDECAR, CSS, OUT] = process.argv.slice(2);
const sha = f => crypto.createHash('sha256').update(fs.readFileSync(f)).digest('hex');
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
class El {
  constructor(tag) { this.tagName = tag; this.children = []; this.attrs = {}; this.dataset = {}; this.className = ''; this._text = ''; this.listeners = {}; this.hidden = false; }
  set textContent(v) { this.children = []; this._text = String(v); }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  append(...n) { this.children.push(...n); }
  replaceChildren(...n) { this.children = n; this._text = ''; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(k, f) { (this.listeners[k] = this.listeners[k] || []).push(f); }
  fire(k, e = {}) { for (const f of this.listeners[k] || []) f(Object.assign({preventDefault() {}, key: '', clientX: 0}, e)); }
  all(p, out = []) { for (const c of this.children) if (c instanceof El) { if (p(c)) out.push(c); c.all(p, out); } return out; }
  child(t) { const e = new El(t); this.append(e); return e; }
  createTHead() { return this.child('thead'); } createTBody() { return this.child('tbody'); } insertRow() { return this.child('tr'); } insertCell() { return this.child('td'); }
  focus() {} setPointerCapture() {} releasePointerCapture() {} getBoundingClientRect() { return {left: 0, width: 860, top: 0, height: 100}; }
  querySelector() { return this.all(e => e.attrs.tabindex === '0')[0]; }
  get value() { return this.attrs.value; } set value(v) { this.attrs.value = String(v); }
  html() {
    if (this.hidden) return '';
    if (this.tagName === 'select') this.children.forEach((o, i) => { o._sel = i === this.selectedIndex; });
    const a = Object.assign({}, this.attrs);
    if (this.className) a.class = this.className;
    for (const [k, v] of Object.entries(this.dataset)) a['data-' + k] = v;
    if (this.tagName === 'option' && this._sel) a.selected = 'selected';
    if (this.tagName === 'input' && this.type) a.type = this.type;
    if (this.checked) a.checked = 'checked';
    const at = Object.entries(a).map(([k, v]) => ` ${k}="${esc(v)}"`).join('');
    const ns = this.tagName === 'svg' ? ' xmlns="http://www.w3.org/2000/svg"' : '';
    return `<${this.tagName}${ns}${at}>${esc(this._text)}${this.children.map(c => c instanceof El ? c.html() : esc(c.textContent)).join('')}</${this.tagName}>`;
  }
}
class Text { constructor(t) { this.textContent = String(t); } }
const d = JSON.parse(fs.readFileSync(SIDECAR, 'utf8'));
const document = {documentElement: {dataset: {language: 'zh'}, lang: 'zh'}, createElement: t => new El(t), createElementNS: (_, t) => new El(t), createTextNode: t => new Text(t)};
const window = {matchMedia: () => ({matches: false})};
vm.runInNewContext(fs.readFileSync(JS, 'utf8'), {window, document});
const box = window.qqqBearHistory.mount(d);
const Q = p => box.all(p);
const cls = c => e => (e.className || '').split(' ').includes(c);
const metrics = () => Object.fromEntries(Q(cls('qb-metrics'))[0].children.map(dv => [dv.children[0].textContent, dv.children[1].textContent]));
const selects = Q(e => e.tagName === 'select');           // [window, selected]
const [spanPick, pick] = selects;
const choose = (sel, value) => { const i = sel.children.findIndex(o => o.value === String(value) || o.textContent === String(value)); if (i < 0) throw new Error('no option ' + value); sel.selectedIndex = i; sel.value = sel.children[i].value; sel.fire('change'); };
const pickWeek = w => { const i = pick.children.findIndex(o => o.textContent.replace('*', '') === w); pick.selectedIndex = i; pick.fire('change'); };
const tableRow = key => { const t = Q(e => e.tagName === 'table')[0]; const head = t.children[0].children[0].children.map(c => c.textContent);
  const r = t.children[1].children.find(r => r.children[0].textContent.replace('*', '') === key); return r && Object.fromEntries(head.map((h, i) => [h, r.children[i].textContent])); };
const snapshots = [];
const snap = (name, title) => {
  const f = path.join(OUT, name + '.html');
  fs.writeFileSync(f, `<!doctype html><html lang="zh"><head><meta charset="utf-8"><title>${esc(title)}</title><style>${fs.readFileSync(CSS, 'utf8')}
body{font-family:"Microsoft YaHei",system-ui,sans-serif;margin:16px;background:#fff;color:#1d2433;width:980px}.offline{font:12px monospace;color:#555;border:1px dashed #999;padding:6px;margin-bottom:8px}</style></head>
<body><div class="offline">离线渲染（非登录浏览器截图）：线上 manifest 指向的 JS sha256 ${sha(JS).slice(0, 12)} · CSS ${sha(CSS).slice(0, 12)} · 侧车 ${sha(SIDECAR).slice(0, 12)} · ${esc(title)}</div>${box.html()}</body></html>`, 'utf8');
  snapshots.push({file: name + '.html', sha256: sha(f), state: title});
};
const out = {inputs: {served_js: path.basename(JS), served_js_sha256: sha(JS), served_css_sha256: sha(CSS), sidecar_sha256: sha(SIDECAR), sidecar_bytes: fs.statSync(SIDECAR).size,
  method: d.method, asOf: d.asOf, weeksSource: d.weeksSource, weeks: d.weeks.length, months: d.months.length}, checks: {}};
const granBtn = label => Q(e => e.tagName === 'button' && cls('qb-segbtn')(e) && e.textContent === label)[0];

// default view: weekly, 26-week window, last week selected
out.checks.default_view = {weekly_pressed: granBtn('按周').attrs['aria-pressed'], window: spanPick.children[spanPick.selectedIndex].textContent};
// A. 2026-11-16
pickWeek('2026-11-16');
const mA = metrics(), rA = tableRow('2026-11-16');
out.checks.A_2026_11_16 = {metrics: mA, table_row: rA,
  pass: mA['看空占比 · 2026-11-16'] === '20.8%' && mA['看空人数 / 有效作者数'] === '36 / 173' && rA['有效作者'] === '173' && rA['看空'] === '36' && rA['看空占比'] === '20.8%'};
snap('A_week_2026-11-16', '按周 · 26 周窗口 · 选中 2026-11-16');
// B / C. full 104-week window, 2025-01-06 selected
choose(spanPick, 104); pickWeek('2025-01-06');
const rows = d.weeks, iGap = rows.findIndex(r => r.week === '2024-12-30');
const svgShare = Q(e => e.tagName === 'svg' && e.attrs['aria-label'] === '看空占比')[0];
const svgChange = Q(e => e.tagName === 'svg' && e.attrs['aria-label'] === '较上周')[0];
const hitsX = Q(e => e.tagName === 'rect' && e.attrs.role === 'button').map(e => [e.attrs['aria-label'], Number(e.attrs.x) + Number(e.attrs.width) / 2]);
const xGap = hitsX.find(([l]) => l.startsWith('2024-12-30'))[1];
const near = (a, b) => Math.abs(Number(a) - b) < 0.01;
const bearLines = svgShare.all(e => e.tagName === 'line' && e.className === 'qb-bear');
const bearDots = svgShare.all(e => e.tagName === 'circle' && (e.attrs.class || '').split(' ').includes('qb-bear'));
const gapMarks = svgShare.all(e => e.tagName === 'text' && /qb-gap|qb-none/.test(e.attrs.class || '')).map(e => ({x: Number(e.attrs.x), mark: e.textContent, cls: e.attrs.class}));
const mC = metrics(), rB = tableRow('2024-12-30'), rC = tableRow('2025-01-06');
out.checks.B_2024_12_30 = {row: {reason: rows[iGap].reason, planned_hours: rows[iGap].planned_hours, bull: rows[iGap].bull, bear: rows[iGap].bear, neutral: rows[iGap].neutral},
  table_row: rB, hit_label: hitsX.find(([l]) => l.startsWith('2024-12-30'))[0],
  line_segments_touching_week: bearLines.filter(l => near(l.attrs.x1, xGap) || near(l.attrs.x2, xGap)).length,
  dots_on_week: bearDots.filter(c => near(c.attrs.cx, xGap)).length, gap_mark_on_week: gapMarks.find(g => Math.abs(g.x - xGap) < 0.01) || null,
  neighbours: ['2024-12-23', '2025-01-06'].map(w => ({week: w, share: tableRow(w)['看空占比']}))};
out.checks.B_2024_12_30.pass = out.checks.B_2024_12_30.line_segments_touching_week === 0 && out.checks.B_2024_12_30.dots_on_week === 0
  && out.checks.B_2024_12_30.gap_mark_on_week && out.checks.B_2024_12_30.gap_mark_on_week.mark === '–' && rB['看空占比'].startsWith('— 未抽样');
out.checks.C_2025_01_06 = {metrics: mC, table_row: rC,
  change_bars_on_week: svgChange.all(e => e.tagName === 'rect' && /qb-rise|qb-fall|qb-flat/.test(e.attrs.class || '') && Math.abs(Number(e.attrs.x) + Number(e.attrs.width) / 2 - hitsX.find(([l]) => l.startsWith('2025-01-06'))[1]) < 0.01).length};
out.checks.C_2025_01_06.pass = mC['较上周'] === '—' && rC['较上周'] === '—' && mC['上期占比 · 2024-12-30'] === '—' && out.checks.C_2025_01_06.change_bars_on_week === 0 && rC['看空占比'] !== '—';
out.checks.series = {gap_marks_in_104_weeks: gapMarks.length, dash: gapMarks.filter(g => g.mark === '–').length, cross: gapMarks.filter(g => g.mark === '×').length,
  bear_dots: bearDots.length, change_bars: svgChange.all(e => e.tagName === 'rect' && /qb-rise|qb-fall|qb-flat/.test(e.attrs.class || '')).length};
snap('BC_week_104_2025-01-06', '按周 · 全部 104 周 · 选中 2025-01-06（2024-12-30 断线）');
// D. switch to monthly
granBtn('按月').fire('click');
const mD = metrics(), last = d.months[d.months.length - 1];
out.checks.D_monthly = {pressed: granBtn('按月').attrs['aria-pressed'], panel_method: box.dataset.method, desc: Q(cls('qb-desc'))[0].textContent,
  period: Q(cls('qb-period'))[0].textContent, months: d.months.length, first: d.months[0].month, last: last.month, metrics: mD,
  window: spanPick.children[spanPick.selectedIndex].textContent, has_final_extras: d.months.some(r => r.bear_likes != null),
  extras_controls: Q(e => e.tagName === 'label' && /长文|点赞/.test(e.textContent)).map(e => e.textContent.trim()),
  filter_note: (Q(e => e.tagName === 'p' && /^过滤/.test(e.textContent))[0] || {textContent: ''}).textContent.slice(0, 60)};
out.checks.D_monthly.pass = out.checks.D_monthly.panel_method === 's1-bare-author-month-final-v1' && out.checks.D_monthly.pressed === 'true'
  && !/16 位作者/.test(out.checks.D_monthly.desc) && out.checks.D_monthly.has_final_extras;
snap('D_month', '按月 · 切换后（月表数据版本）');
out.snapshots = snapshots;
out.pass = ['A_2026_11_16', 'B_2024_12_30', 'C_2025_01_06', 'D_monthly'].every(k => out.checks[k].pass);
fs.writeFileSync(path.join(OUT, 'accept.json'), JSON.stringify(out, null, 1), 'utf8');
console.log(JSON.stringify(out, null, 1));
process.exit(out.pass ? 0 : 1);
