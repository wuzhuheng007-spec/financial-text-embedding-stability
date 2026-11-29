/* QQQ bearish author share by calendar month, read-only (sidecar beside the stance store, see bear_history_read.py).
   One vote per author in a month. Share = bearish / (bullish + bearish + neutral); excluded (irrelevant or undecidable)
   votes are counted apart. A month with no eligible author has no share (the line breaks there); a month with eligible
   authors and no bearish vote is 0 %. The change is this month's share minus the previous month's, in percentage points;
   it is left empty when either month has no share, and a missing month is never skipped over.
   Only a click / tap or a key changes the selected month; hovering or scrolling never does. */
(() => {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const SAMPLED = 's1-bare-author-month-text-review-v1', FINAL = 's1-bare-author-month-final-v1';
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  }
  function svg(tag, attrs, text) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, String(v));
    if (text != null) e.textContent = text;
    return e;
  }
  const eligible = r => r.bull + r.bear + r.neutral;
  const share = (r, key) => { const n = eligible(r); return n > 0 ? 100 * r[key] / n : null; };
  function change(rows, i) {                     // against the month right before, never the last month that has a value
    if (i <= 0) return null;
    const a = share(rows[i], 'bear'), b = share(rows[i - 1], 'bear');
    return a == null || b == null ? null : a - b;
  }
  function mount(history) {
    const rows = history.months, last = rows.length - 1;
    const english = /^en/i.test(document.documentElement.dataset.language || document.documentElement.lang || '');
    const t = (zh, en) => english ? en : zh;
    const pct = x => x == null ? '—' : x.toFixed(1) + '%';
    const pp = x => x == null ? '—' : (x > 0 ? '+' : x < 0 ? '-' : '') + Math.abs(x).toFixed(1) + t(' 个百分点', ' pp');
    const next = new Date(Date.parse(history.asOf + 'T00:00:00Z') + 864e5).toISOString().slice(0, 7);
    const partial = rows[last].month === history.asOf.slice(0, 7) && next === rows[last].month;     // the as-of day is not the month's last day
    const monthName = r => r.month + (r === rows[last] && partial ? '*' : '');
    const sampled = history.method === SAMPLED;

    const box = el('section', 'qb-panel'); box.dataset.method = history.method;
    const head = el('header', 'qb-head');
    head.append(el('h3', '', t('QQQ 看空作者占比 · 近两年月度抽样', 'QQQ bearish author share · two-year monthly sample')),
      el('span', 'qb-period', `${rows[0].month} — ${rows[last].month} · ` + t(`当月数据截至 ${history.asOf}`, `current month through ${history.asOf}`)));
    const desc = el('p', 'qb-desc', sampled
      ? t('近 24 个自然月 · 每月抽取 16 位作者、每位一帖，由 Codex 按正文判读 · 看空占比 = 看空 /（看多 + 看空 + 中性）',
          'Last 24 calendar months · 16 authors drawn per month, one post each, read by Codex from the text · bearish share = bearish / (bullish + bearish + neutral)')
      : t('近 24 个自然月 · S1 完整查询小时 · 每位作者按当月有效帖子投一票，同票为中性 · 看空占比 = 看空 /（看多 + 看空 + 中性）',
          'Last 24 calendar months · complete S1 search hours · one vote per author from that month\'s valid posts, ties neutral · bearish share = bearish / (bullish + bearish + neutral)'));
    const apart = el('p', 'qb-apart', t('这是“近两年月度抽样”，与下方“近期每三交易日分组”的样本和口径不同：两处的数值不能连成一条线，也不能相减。',
      'This two-year monthly sample and the recent three-session groups below come from different samples and rules: their values cannot be joined into one line or subtracted.'));

    const tools = el('div', 'qb-tools'), pick = el('select'), bullBox = el('input');
    const pickLabel = el('label', '', t('月份 ', 'Month ')); pickLabel.append(pick);
    rows.forEach(r => { const o = el('option', '', monthName(r)); o.value = r.month; pick.append(o); });
    const compare = el('label', 'qb-check'); bullBox.type = 'checkbox';
    compare.append(bullBox, document.createTextNode(t(' 叠加看多占比', ' Overlay bullish share')));
    tools.append(pickLabel, compare);

    const metrics = el('div', 'qb-metrics'); metrics.setAttribute('aria-live', 'polite');
    const counts = el('p', 'qb-counts');
    const plot = el('div', 'qb-scroll');
    const legend = el('p', 'qb-legend', t('红线和实心点：看空占比 · 柱：看空占比较上月的变化（向上为更看空），单位个百分点 · 下方：QQQ 未复权展示收盘价（moomoo 日线，独立纵轴）',
      'Red line and dots: bearish share · bars: change in bearish share from the month before (up = more bearish), in percentage points · bottom: QQQ unadjusted display close (moomoo daily bars, own axis)'));
    const explain = el('details', 'qb-method');
    explain.append(el('summary', '', t('样本、计算方法与逐月数字', 'Sample, method and monthly figures')),
      el('p', '', sampled
        ? t('从 S1 已完整返回的英文 QQQ 查询小时中，每月按固定哈希抽取 16 位作者，每位抽一帖，打乱后由 Codex 只看正文判读一次；无关或方向无法判定的帖子记为“排除”，不进分母。每月样本小，一位作者就能让占比变动 6 个百分点以上。不是人工判读，也不是模型全量结果。',
            'From the S1 English QQQ search hours that returned in full, 16 authors per month are drawn by a fixed hash, one post each, shuffled and read once by Codex from the text only; irrelevant or undecidable posts are "excluded" and not in the denominator. The monthly sample is small: one author can move the share by 6 points or more. This is neither a human reading nor the full model run.')
        : t('S1 完整查询小时内，每位作者按当月有效帖子的多数方向投一票，同票为中性；与“每人抽一帖”的抽样版方法不同。',
            'Within complete S1 search hours each author casts one vote per month by the majority of their valid posts, ties neutral; a different method from the one-post-per-author sample.')),
      el('p', '', t('收盘价取当月最后一个有合格价格的交易日，未复权，只用于对照日期，不参与收益计算；* 表示当月尚未结束。',
        'The close is the last session in the month with an eligible price, unadjusted, for date reference only and never used for returns; * marks a month still in progress.')));
    const table = el('table', 'qb-table'), tableWrap = el('div', 'qb-scroll');
    const hr = table.createTHead().insertRow();
    [t('月份', 'Month'), t('看空', 'Bearish'), t('看多', 'Bullish'), t('中性', 'Neutral'), t('排除', 'Excluded'), t('有效作者', 'Eligible'),
     t('看空占比', 'Bearish share'), t('较上月', 'Change'), t('收盘日', 'Close date'), t('收盘价 USD', 'Close USD')].forEach(v => hr.append(el('th', '', v)));
    const body = table.createTBody();
    rows.forEach((r, i) => {
      const row = body.insertRow();
      [monthName(r), r.bear, r.bull, r.neutral, r.unknown, eligible(r), pct(share(r, 'bear')), pp(change(rows, i)), r.priceDate || '—',
       r.close == null ? '—' : r.close.toFixed(2)].forEach(v => { row.insertCell().textContent = String(v); });
    });
    tableWrap.append(table); explain.append(tableWrap);
    box.append(head, desc, apart, tools, metrics, counts, plot, legend, explain);

    let selected = last;
    const W = window.matchMedia('(max-width:620px)').matches ? 450 : 860, L = 52, R = 20, right = W - R;
    const x = i => L + (right - L) * i / Math.max(rows.length - 1, 1);
    function render(refocus = false) {
      const r = rows[selected], n = eligible(r), prev = selected > 0 ? rows[selected - 1] : null;
      pick.selectedIndex = selected;
      metrics.replaceChildren();
      const add = (name, value, cls = '') => { const d = el('div'); d.append(el('small', '', name), el('strong', cls, value)); metrics.append(d); };
      add(t('看空占比', 'Bearish share') + ' · ' + monthName(r), n ? pct(share(r, 'bear')) : t('缺值（有效作者为 0）', 'missing (no eligible author)'), 'qb-hot');
      add(t('看空人数 / 有效作者数', 'Bearish / eligible authors'), `${r.bear} / ${n}`);
      add(t('上月占比', 'Previous month') + (prev ? ' · ' + prev.month : ''), prev ? pct(share(prev, 'bear')) : '—');
      add(t('较上月', 'Month over month'), pp(change(rows, selected)), 'qb-hot');
      add(t('收盘价', 'Close') + ' · ' + (r.priceDate || '—'), r.close == null ? '—' : '$' + r.close.toFixed(2));
      counts.textContent = t(`${monthName(r)}：看多 ${r.bull} · 看空 ${r.bear} · 中性 ${r.neutral} · 排除 ${r.unknown}（共 ${r.bull + r.bear + r.neutral + r.unknown} 票）`,
        `${monthName(r)}: bullish ${r.bull} · bearish ${r.bear} · neutral ${r.neutral} · excluded ${r.unknown} (${r.bull + r.bear + r.neutral + r.unknown} votes)`);

      const g = svg('svg', {viewBox: `0 0 ${W} 400`, role: 'group', 'aria-label': t('看空占比、月度变化和 QQQ 收盘价', 'Bearish share, monthly change and QQQ close')});
      const line = (x1, y1, x2, y2, cls) => g.append(svg('line', {x1, y1, x2, y2, class: cls}));
      const label = (xx, yy, txt, anchor = 'start', cls = 'qb-axis') => g.append(svg('text', {x: xx, y: yy, 'text-anchor': anchor, class: cls}, txt));
      const y = v => 146 - v * 1.2;                                   // 0-100 % -> 146..26
      label(L, 14, t('看空占比 %', 'Bearish share %'));
      for (const tick of [0, 25, 50, 75, 100]) { line(L, y(tick), right, y(tick), 'qb-grid'); label(L - 8, y(tick) + 4, tick + '%', 'end'); }
      function trace(values, scale, cls, radius) {
        let prior = null;
        values.forEach((v, i) => {
          if (v == null) { prior = null; return; }
          if (prior != null) line(x(i - 1), scale(prior), x(i), scale(v), cls);
          g.append(svg('circle', {cx: x(i), cy: scale(v), r: radius, class: cls}));
          prior = v;
        });
      }
      if (bullBox.checked) trace(rows.map(q => share(q, 'bull')), y, 'qb-bull', 2.4);
      trace(rows.map(q => share(q, 'bear')), y, 'qb-bear', 3.8);
      rows.forEach((q, i) => { if (!eligible(q)) label(x(i), y(0) - 6, '×', 'middle', 'qb-axis qb-none'); });
      label(L, 178, t('看空占比较上月 · 个百分点', 'Change in bearish share · percentage points'));
      const changes = rows.map((_, i) => change(rows, i));
      const bound = Math.max(10, Math.ceil(Math.max(...changes.map(d => Math.abs(d || 0))) / 10) * 10), zero = 228, half = 34;
      line(L, zero, right, zero, 'qb-zero'); label(L - 8, zero + 4, '0', 'end');
      label(L - 8, zero - half + 4, '+' + bound, 'end'); label(L - 8, zero + half + 4, '-' + bound, 'end');
      changes.forEach((d, i) => {
        if (d == null) return;
        const dy = d / bound * half;
        g.append(svg('rect', {x: x(i) - 5, y: Math.min(zero, zero - dy), width: 10, height: Math.max(1, Math.abs(dy)), class: d > 0 ? 'qb-rise' : d < 0 ? 'qb-fall' : 'qb-flat'}));
      });
      label(L, 290, t('QQQ 未复权展示收盘价 · 美元', 'QQQ unadjusted display close · USD'));
      const prices = rows.map(q => q.close).filter(Number.isFinite);
      if (prices.length) {
        const lo = Math.min(...prices), hi = Math.max(...prices);
        trace(rows.map(q => q.close), v => 358 - (v - lo) / (hi - lo || 1) * 48, 'qb-price', 2.3);
        label(L - 8, 314, Math.round(hi), 'end'); label(L - 8, 362, Math.round(lo), 'end');
      } else label(L, 336, t('没有可配对的收盘价', 'No close to pair'), 'start');
      line(x(selected), 22, x(selected), 364, 'qb-cursor');
      const step = (right - L) / Math.max(rows.length - 1, 1);
      rows.forEach((q, i) => {
        if (i === 0 || i === last || (i % 6 === 0 && last - i > 5)) label(x(i), 386, monthName(q), i === last ? 'end' : i === 0 ? 'start' : 'middle');   // no label crowding the last one
        const hit = svg('rect', {x: x(i) - step / 2, y: 18, width: step, height: 350, fill: 'transparent', class: 'qb-hit', role: 'button',
          tabindex: i === selected ? '0' : '-1', 'aria-pressed': String(i === selected), 'aria-label': `${monthName(q)} · ${pct(share(q, 'bear'))}`});
        hit.addEventListener('click', () => { selected = i; render(true); });          // keep keyboard focus on the chosen month after the redraw
        hit.addEventListener('keydown', e => {
          const to = {ArrowRight: Math.min(i + 1, last), ArrowLeft: Math.max(i - 1, 0), Home: 0, End: last, Enter: i, ' ': i}[e.key];
          if (to != null) { e.preventDefault(); selected = to; render(true); }
        });
        g.append(hit);
      });
      plot.replaceChildren(g);
      if (refocus) { const f = g.querySelector('[tabindex="0"]'); if (f) f.focus({preventScroll: true}); }
    }
    pick.addEventListener('change', () => { selected = pick.selectedIndex; render(); });
    bullBox.addEventListener('change', () => render());
    render();
    return box;
  }
  window.qqqBearHistory = {mount, share, change};
})();
