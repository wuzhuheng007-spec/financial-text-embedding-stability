/* QQQ bearish author share by calendar month (and by Monday-to-Sunday week once the full S1 build supplies weeks),
   read-only (sidecar beside the stance store, see bear_history_read.py).
   One vote per author in a period. Share = bearish / (bullish + bearish + neutral); excluded (irrelevant or undecidable)
   votes are counted apart. A period with no eligible author has no share (the line breaks there); a period with eligible
   authors and no bearish vote is 0 %. The change is this period's share minus the previous period's, in percentage
   points; it is left empty when either has no share, and a missing period is never skipped over.
   Three framed panels share one visible window: bearish share, its change, and QQQ's move inside the window (or its
   close). The window is set by dragging the overview strip (body to move, edges to resize), by its buttons or keys.
   Only a click / tap, a drag on the strip or a key changes anything; hovering or wheel scrolling never does. */
(() => {
  'use strict';
  const NS = 'http://www.w3.org/2000/svg';
  const SAMPLED = 's1-bare-author-month-text-review-v1';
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
  // a week with a reason has no share even with eligible authors (a staged week whose plan pages did not all return)
  const share = (r, key) => { const n = eligible(r); return n > 0 && !r.reason ? 100 * r[key] / n : null; };
  const partial = r => r.status === 'PARTIAL';    // staged week: some posts still unclassified (a hollow point)
  // the final build only: bearish share among authors voting on long posts, and the likes of bearish posts among the
  // likes of bullish and bearish posts (each post's likes capped at the build's 99th percentile)
  const longShare = r => { if (r.long_bear == null) return null; const n = r.long_bull + r.long_bear + r.long_neutral; return n > 0 ? 100 * r.long_bear / n : null; };
  const likeShare = r => { if (r.bear_likes == null) return null; const n = r.bull_likes + r.bear_likes; return n > 0 ? 100 * r.bear_likes / n : null; };
  const filled = r => r.fill_hours > 0;           // a week topped up by the week-fill collection (qqq-x-week-fill-v1)
  const staged = (rows, i) => i > 0 && (partial(rows[i]) || partial(rows[i - 1]));   // a change that involves a staged value
  function change(rows, i) {                     // against the period right before, never the last period that has a value
    if (i <= 0) return null;
    const a = share(rows[i], 'bear'), b = share(rows[i - 1], 'bear');
    return a == null || b == null ? null : a - b;
  }
  function move(rows, i) {                       // close against the period right before, in %
    if (i <= 0) return null;
    const a = rows[i].close, b = rows[i - 1].close;
    return Number.isFinite(a) && Number.isFinite(b) && b > 0 ? 100 * (a / b - 1) : null;
  }
  function ticks(lo, hi, count) {                // round tick values that cover [lo, hi]
    if (!(hi > lo)) { hi = lo + 1; lo -= 1; }
    const raw = (hi - lo) / count, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw);
    const out = [];
    for (let v = Math.floor(lo / step) * step; v <= hi + step * 1e-9; v += step) out.push(Math.round(v / step) * step);
    if (out[out.length - 1] < hi) out.push(out[out.length - 1] + step);
    return out;
  }

  function mount(history) {
    const english = /^en/i.test(document.documentElement.dataset.language || document.documentElement.lang || '');
    const t = (zh, en) => english ? en : zh;
    const mobile = window.matchMedia('(max-width:620px)').matches;
    const pct = x => x == null ? '—' : x.toFixed(1) + '%';
    const pp = x => x == null ? '—' : (x > 0 ? '+' : x < 0 ? '-' : '') + Math.abs(x).toFixed(1) + t(' 个百分点', ' pp');
    const signed = x => x == null ? '—' : (x > 0 ? '+' : x < 0 ? '-' : '') + Math.abs(x).toFixed(1) + '%';
    const sampled = history.method === SAMPLED;
    const asOf = history.asOf;
    const weekly = Array.isArray(history.weeks) && history.weeks.length > 0;
    const stage = history.weeksSource === 'STAGE' ? history.weeksStage : null;   // staged weeks of a running S1 pass
    const GRAN = {
      month: {rows: history.months, spans: [6, 12, 24], span: 12, word: t('月', 'month'), prev: t('较上月', 'Month over month'),
        name: (r, last) => r.month + (last && r.month === asOf.slice(0, 7) &&
          new Date(Date.parse(asOf + 'T00:00:00Z') + 864e5).toISOString().slice(0, 7) === r.month ? '*' : ''),
        tick: r => r.month},
      week: {rows: weekly ? history.weeks : [], spans: [13, 26, 52, 104], span: 26, word: t('周', 'week'), prev: t('较上周', 'Week over week'),
        name: (r, last) => r.week + (last && Date.parse(r.week + 'T00:00:00Z') + 6 * 864e5 > Date.parse(asOf + 'T00:00:00Z') ? '*' : ''),
        tick: r => r.week.slice(2)},
    };
    let gran = weekly ? 'week' : 'month';
    const G = () => GRAN[gran];
    const rowsOf = () => G().rows;
    const nameOf = i => G().name(rowsOf()[i], i === rowsOf().length - 1);
    let selected, start, span, priceMode = 'move';
    function reset() {
      const n = rowsOf().length;
      span = Math.min(G().span, n); start = n - span; selected = n - 1;
    }
    reset();

    const box = el('section', 'qb-panel'); box.dataset.method = history.method;
    const head = el('header', 'qb-head');
    const period = el('span', 'qb-period');
    head.append(el('h3', '', t('QQQ 看空作者占比 · 近两年', 'QQQ bearish author share · last two years')), period);
    const desc = el('p', 'qb-desc', sampled
      ? t('近 24 个自然月 · 每月抽取 16 位作者、每位一帖，由 Codex 按正文判读 · 看空占比 = 看空 /（看多 + 看空 + 中性）',
          'Last 24 calendar months · 16 authors drawn per month, one post each, read by Codex from the text · bearish share = bearish / (bullish + bearish + neutral)')
      : t('近 24 个自然月 · S1 完整查询小时 · 每位作者按该期有效帖子投一票，同票为中性 · 看空占比 = 看空 /（看多 + 看空 + 中性）',
          'Last 24 calendar months · complete S1 search hours · one vote per author from that period\'s valid posts, ties neutral · bearish share = bearish / (bullish + bearish + neutral)'));
    const monthDesc = desc.textContent;              // weeks (staged or final) follow the full S1 method, never the monthly sample's
    const weekDesc = t('近 104 个自然周（周一至周日） · S1 完整查询小时 · 每位作者按该周已分类有效帖子的多数方向投一票，同票为中性 · 看空占比 = 看空 /（看多 + 看空 + 中性）',
      'Last 104 calendar weeks (Monday to Sunday) · complete S1 search hours · one vote per author from that week’s classified valid posts, ties neutral · bearish share = bearish / (bullish + bearish + neutral)');
    // the note naming what this panel is follows the grouping: the weekly view and the full monthly build are not the old monthly sample
    const apartText = () => {
      const what = gran === 'week' ? t('近两年按周统计', 'two-year weekly series') : sampled ? t('近两年月度抽样', 'two-year monthly sample') : t('近两年按月统计', 'two-year monthly series');
      return t(`这是“${what}”，与下方“近期每三交易日分组”的样本和口径不同：两处的数值不能连成一条线，也不能相减。`,
        `This ${what} and the recent three-session groups below come from different samples and rules: their values cannot be joined into one line or subtracted.`);
    };
    const apart = el('p', 'qb-apart', '');

    // controls: period size, window length, selected period, bullish overlay
    const tools = el('div', 'qb-tools');
    const granBox = el('div', 'qb-seg'); granBox.setAttribute('role', 'group'); granBox.setAttribute('aria-label', t('分组', 'Grouping'));
    const granButtons = {};
    for (const [k, zh, en] of [['month', '按月', 'Monthly'], ['week', '按周', 'Weekly']]) {
      const b = el('button', 'qb-segbtn', t(zh, en)); b.type = 'button'; granButtons[k] = b;
      if (k === 'week' && !weekly) {
        b.disabled = true;
        b.title = t('按周分组要等 S1 全量分类完成后生成；当前抽样每月 16 帖，按周不足以计算。', 'Weekly groups come with the full S1 classification; the current sample of 16 posts a month is too thin per week.');
      }
      b.addEventListener('click', () => { if (gran !== k && !b.disabled) { gran = k; reset(); fill(); render(); } });
      granBox.append(b);
    }
    const spanPick = el('select'), spanLabel = el('label', '', t('窗口 ', 'Window ')); spanLabel.append(spanPick);
    const pick = el('select'), pickLabel = el('label', '', t('选中 ', 'Selected ')); pickLabel.append(pick);
    const bullBox = el('input'), compare = el('label', 'qb-check'); bullBox.type = 'checkbox';
    compare.append(bullBox, document.createTextNode(t(' 叠加看多占比', ' Overlay bullish share')));
    const finalExtras = history.months.some(r => r.bear_likes != null);
    const longBox = el('input'), likeBox = el('input'); longBox.type = likeBox.type = 'checkbox';
    const longLabel = el('label', 'qb-check'), likeLabel = el('label', 'qb-check');
    longLabel.append(longBox, document.createTextNode(t(' 叠加长文看空占比', ' Overlay long-post bearish share')));
    likeLabel.append(likeBox, document.createTextNode(t(' 叠加点赞加权看空占比', ' Overlay like-weighted bearish share')));
    tools.append(granBox, spanLabel, pickLabel, compare, ...(finalExtras ? [longLabel, likeLabel] : []));
    const stageNote = el('p', 'qb-note qb-stage-note', stage
      ? t(`阶段版周线（非正式）：S1 分类仍在进行，快照 ${stage.snapshotAt.replace('T', ' ').replace('Z', ' UTC')}，已导入 ${stage.chunksImported}/${stage.chunksTotal} 块。实心点 = 本周计划页和分类都已完整；空心点 = 计划页完整、部分帖子已分类，未分类的帖子不计入任何方向；分类失败单独计数，不算中性。涉及空心点的“较上周”是阶段值。`,
          `Staged weekly line (not final): S1 classification is still running; snapshot ${stage.snapshotAt.replace('T', ' ').replace('Z', ' UTC')}, ${stage.chunksImported}/${stage.chunksTotal} chunks imported. Solid dot = the week's plan pages and classification are complete; hollow dot = plan pages complete and some posts classified; unclassified posts count for no direction; classification failures are counted apart, never as neutral. A week-over-week change involving a hollow dot is a staged value. `)
        + (stage.fill ? t('标“补抽”的周来自另行补采（每个原先未抽样的周补 1 天 6 个小时，同一查询），只用于网页周线，不进入十年实验。',
          'Weeks marked "fill" come from a separate top-up collection (1 day, 6 hours of the same query for each week S1 did not sample); they are used only for this page, never in the ten-year experiment. ') : '')
        + t('正式周表通过校验后自动替换本版。', 'The final weekly table replaces this once it passes validation.')
      : '');
    stageNote.hidden = true;
    const weekNote = el('p', 'qb-note', weekly
      ? t('按周：每周的数值只来自 S1 当周抽中的 1–3 天搜索小时里发帖的作者，不代表整周 X 上的市场情绪。没有抽样、抽样未采到、有采样但无有效作者、分类未完成的周分别标出原因，比例留空并断线，不用相邻周补；较上周只和紧邻的上一日历周比较。',
          'Weekly: each value comes only from authors posting in the 1-3 sampled days of S1 search hours that week; it is not the market mood of the whole week on X. Weeks not sampled, sampled but not collected, sampled with no eligible author, or not yet classified are marked with their reason, left empty and the line breaks; no neighbour fills them. Week over week compares only with the calendar week right before.')
      : t('按周分组要等 S1 全量分类完成后提供（S1 每月抽 4 天，近两年约 67 周有搜索数据）。现在显示按月。',
          'Weekly groups arrive with the full S1 classification (S1 samples 4 days a month; about 67 of the last 104 weeks have searches). Monthly for now.'));

    const metrics = el('div', 'qb-metrics'); metrics.setAttribute('aria-live', 'polite');
    const counts = el('p', 'qb-counts');

    // three framed panels, each with its own title and axis
    const card = (title) => {
      const c = el('figure', 'qb-card'), cap = el('figcaption', 'qb-cap'), name = el('span', 'qb-cap-title', title), plot = el('div', 'qb-scroll');
      cap.append(name); c.append(cap, plot); return {card: c, cap, name, plot};
    };
    const shareCard = card(t('看空占比 %', 'Bearish share %'));
    const changeCard = card('');
    const priceCard = card('');
    const priceSeg = el('div', 'qb-seg qb-seg-small'); priceSeg.setAttribute('role', 'group');
    const priceButtons = {};
    for (const [k, zh, en] of [['move', '窗口内涨跌 %', 'Move in window %'], ['close', '收盘价', 'Close']]) {
      const b = el('button', 'qb-segbtn', t(zh, en)); b.type = 'button'; priceButtons[k] = b;
      b.addEventListener('click', () => { priceMode = k; render(); });
      priceSeg.append(b);
    }
    priceCard.cap.append(priceSeg);
    const cards = el('div', 'qb-cards'); cards.append(shareCard.card, changeCard.card, priceCard.card);

    // overview strip: the whole range, with the visible window as a draggable frame
    const brush = el('div', 'qb-brush');
    const brushHead = el('div', 'qb-brush-head'), brushText = el('span', 'qb-brush-text');
    const nav = (txt, label, fn) => { const b = el('button', 'qb-nav', txt); b.type = 'button'; b.setAttribute('aria-label', label); b.addEventListener('click', fn); return b; };
    brushHead.append(nav('‹', t('窗口前移', 'Move window earlier'), () => shift(-Math.max(1, Math.floor(span / 2)))), brushText,
      nav('›', t('窗口后移', 'Move window later'), () => shift(Math.max(1, Math.floor(span / 2)))));
    const brushPlot = el('div', 'qb-brush-plot');
    brush.append(brushHead, brushPlot, el('p', 'qb-hint', t('拖动框体前后移动时间窗口，拖动两侧边缘改变长度；也可用 ‹ › 或方向键。',
      'Drag the frame to move the window, drag its edges to resize it; or use ‹ › or the arrow keys.')));

    const legend = el('p', 'qb-legend', t('红线和实心点：看空占比（阶段版的空心点 = 部分分类）· 横线 –：未抽样 · ×：其他缺失原因 · 柱：看空占比较上一期的变化（向上为更看空），单位个百分点 · 价格：QQQ 未复权展示收盘价（moomoo 日线），默认显示相对窗口第一期的涨跌幅',
      'Red line and dots: bearish share (hollow in the staged version = partly classified) · dash –: not sampled · ×: other missing reasons · bars: change in bearish share from the period before (up = more bearish), in percentage points · price: QQQ unadjusted display close (moomoo daily bars), shown by default as the move since the first period in the window'));
    const explain = el('details', 'qb-method');
    const tableWrap = el('div', 'qb-scroll qb-table-wrap');
    explain.append(el('summary', '', t('样本、计算方法与逐期数字', 'Sample, method and figures by period')),
      el('p', '', sampled
        ? t('从 S1 已完整返回的英文 QQQ 查询小时中，每月按固定哈希抽取 16 位作者，每位抽一帖，打乱后由 Codex 只看正文判读一次；无关或方向无法判定的帖子记为“排除”，不进分母。每月样本小，一位作者就能让占比变动 6 个百分点以上。不是人工判读，也不是模型全量结果。',
            'From the S1 English QQQ search hours that returned in full, 16 authors per month are drawn by a fixed hash, one post each, shuffled and read once by Codex from the text only; irrelevant or undecidable posts are "excluded" and not in the denominator. The monthly sample is small: one author can move the share by 6 points or more. This is neither a human reading nor the full model run.')
        : t('S1 完整查询小时内，每位作者按该期有效帖子的多数方向投一票，同票为中性；与“每人抽一帖”的抽样版方法不同。',
            'Within complete S1 search hours each author casts one vote per period by the majority of their valid posts, ties neutral; a different method from the one-post-per-author sample.')),
      ...(finalExtras ? [el('p', '', t(`过滤（${history.filter}）：重复出现的推广模板、一句话加一串股票代码、几个词加一个链接、推广用语的帖子不进作者投票（标签保留），本次共过滤 ${history.filtered_posts} / ${history.posts} 帖。长文 = 去掉链接、代码、标签、@ 和数字后至少 ${history.longWords} 个词。点赞加权看空占比 = 看空帖点赞 /（看多帖点赞 + 看空帖点赞），每帖点赞封顶 ${history.likeCap}（第 99 百分位）；点赞是快照时可见的数，较早的帖子累积时间更长。`,
        `Filter (${history.filter}): repeated promotional templates, one line followed by a pile of tickers, a few words and a link, and promotional wording are left out of the author votes (their labels are kept); ${history.filtered_posts} of ${history.posts} posts this build. Long post = at least ${history.longWords} words once links, tickers, tags, mentions and numbers are dropped. Like-weighted bearish share = likes of bearish posts / (likes of bullish + bearish posts), each post capped at ${history.likeCap} likes (99th percentile); likes are those visible at the snapshot, so older posts had longer to collect them.`))] : []),
      el('p', '', t('收盘价取该期最后一个有合格价格的交易日，未复权（不含分红），只作展示，不参与收益计算；涨跌幅由这些展示收盘价相除得到。* 表示该期尚未结束。',
        'The close is the last session in the period with an eligible price, unadjusted (dividends not included), for display only and never used for returns; moves are ratios of these display closes. * marks a period still in progress.')),
      tableWrap);
    box.append(head, desc, apart, tools, stageNote, weekNote, metrics, counts, brush, cards, legend, explain);

    function missingText(r) {                      // why a period has no share; a week says which of the four reasons
      const why = {NOT_SAMPLED: t('未抽样（S1 本周没有安排搜索）', 'not sampled (S1 scheduled no search this week)'),
        NOT_COLLECTED: t('已安排抽样但未采到', 'sampled but nothing collected'),
        NO_ELIGIBLE_AUTHOR: t('有采样但无有效作者', 'sampled, no eligible author'),
        CLASSIFICATION_PENDING: t('分类尚未完成', 'classification not finished'),
        PLAN_INCOMPLETE: t(`计划页不完整（${r.incomplete_hours} / ${r.planned_hours} 个搜索小时未完整返回）`, `plan pages incomplete (${r.incomplete_hours} of ${r.planned_hours} search hours did not return in full)`)}[r.reason];
      return why || (r.hours === 0 ? t('未采集（本期无搜索小时）', 'not collected (no search hour)') : t('缺值（有效作者为 0）', 'missing (no eligible author)'));
    }
    function fill() {                               // everything that depends on the grouping but not on the window
      const rows = rowsOf(), g = G();
      for (const k in granButtons) granButtons[k].setAttribute('aria-pressed', String(k === gran));
      weekNote.hidden = weekly && gran === 'month';
      stageNote.hidden = !stage || gran !== 'week';
      desc.textContent = gran === 'week' ? weekDesc : monthDesc;
      apart.textContent = apartText();
      period.textContent = `${nameOf(0)} — ${nameOf(rows.length - 1)} · ` + t(`数据截至 ${asOf}`, `data through ${asOf}`);
      changeCard.name.textContent = t(`看空占比${g.prev} · 个百分点`, `Change in bearish share, ${g.prev.toLowerCase()} · percentage points`);
      spanPick.replaceChildren();
      for (const s of g.spans.filter(s => s < rows.length).concat([rows.length])) {
        const o = el('option', '', s === rows.length ? t(`全部 ${s} ${g.word}`, `all ${s} ${g.word}s`) : t(`${s} ${g.word}`, `${s} ${g.word}s`));
        o.value = String(s); spanPick.append(o);
      }
      pick.replaceChildren();
      rows.forEach((_, i) => { const o = el('option', '', nameOf(i)); o.value = String(i); pick.append(o); });
      const table = el('table', 'qb-table'), hr = table.createTHead().insertRow();
      [gran === 'week' ? t('周（周一）', 'Week (Monday)') : t('月份', 'Month'), t('搜索小时', 'Search hours'), t('看空', 'Bearish'), t('看多', 'Bullish'),
       t('中性', 'Neutral'), t('排除', 'Excluded'), t('有效作者', 'Eligible'), t('看空占比', 'Bearish share'), g.prev, t('收盘日', 'Close date'),
       t('收盘价 USD', 'Close USD'), t('收盘涨跌', 'Close move'),
       ...(stage && gran === 'week' ? [t('状态', 'State'), t('已分类 / 待分类帖', 'Posts classified / to classify'), t('分类失败', 'Classification failures')] : [])].forEach(v => hr.append(el('th', '', v)));
      const body = table.createTBody();
      rows.forEach((r, i) => {
        const row = body.insertRow();
        const d = change(rows, i);
        [nameOf(i), r.hours, r.bear, r.bull, r.neutral, r.unknown, eligible(r), share(r, 'bear') == null ? '— ' + missingText(r) : pct(share(r, 'bear')),
         pp(d) + (d != null && staged(rows, i) ? t('（阶段值）', ' (staged)') : ''), r.priceDate || '—',
         r.close == null ? '—' : r.close.toFixed(2), signed(move(rows, i)),
         ...(stage && gran === 'week' ? [(r.status === 'FULL' ? t('完整', 'complete') : r.status === 'PARTIAL' ? t('部分分类', 'partly classified') : t('缺失', 'missing')) + (filled(r) ? t('（补抽）', ' (fill)') : ''),
           `${r.posts_classified} / ${r.posts_to_classify}`, r.classification_failed] : [])].forEach(v => { row.insertCell().textContent = String(v); });
      });
      tableWrap.replaceChildren(table);
    }

    const W = mobile ? 450 : 860, L = mobile ? 58 : 52, R = mobile ? 14 : 20, right = W - R;
    const visible = () => { const out = []; for (let i = start; i < start + span; i++) out.push(i); return out; };
    const xOf = i => span <= 1 ? (L + right) / 2 : L + (right - L) * (i - start) / (span - 1);
    function shift(by) { setWindow(start + by, span); }
    function setWindow(s, n) {
      const total = rowsOf().length;
      n = Math.max(Math.min(4, total), Math.min(total, Math.round(n)));
      s = Math.max(0, Math.min(total - n, Math.round(s)));
      if (s === start && n === span) return;
      start = s; span = n;
      selected = Math.max(start, Math.min(start + span - 1, selected));     // the selection stays inside the window
      render();
    }

    function chart(cardObj, height, aria) {
      const g = svg('svg', {viewBox: `0 0 ${W} ${height}`, role: 'group', 'aria-label': aria});
      cardObj.plot.replaceChildren(g);
      const line = (x1, y1, x2, y2, cls) => g.append(svg('line', {x1, y1, x2, y2, class: cls}));
      const label = (xx, yy, txt, anchor = 'start', cls = 'qb-axis') => g.append(svg('text', {x: xx, y: yy, 'text-anchor': anchor, class: cls}, txt));
      return {g, line, label};
    }
    function trace(c, values, scale, cls, radius, hollow = () => false) {
      let prior = null;
      visible().forEach(i => {
        const v = values[i];
        if (v == null) { prior = null; return; }
        if (prior != null) c.line(xOf(i - 1), scale(prior), xOf(i), scale(v), cls);
        c.g.append(svg('circle', {cx: xOf(i), cy: scale(v), r: radius, class: cls + (hollow(i) ? ' qb-partial' : '')}));
        prior = v;
      });
    }
    function hits(c, top, height, focusable) {     // the click / tap / key targets; only the first panel's are in the tab order
      const step = (right - L) / Math.max(span - 1, 1), last = rowsOf().length - 1;
      visible().forEach(i => {
        const attrs = {x: xOf(i) - step / 2, y: top, width: step, height, fill: 'transparent', class: 'qb-hit'};
        if (focusable) Object.assign(attrs, {role: 'button', tabindex: i === selected ? '0' : '-1', 'aria-pressed': String(i === selected),
          'aria-label': `${nameOf(i)} · ${pct(share(rowsOf()[i], 'bear'))}`});
        else attrs['aria-hidden'] = 'true';
        const hit = svg('rect', attrs);
        hit.addEventListener('click', () => { selected = i; render(focusable); });     // keep keyboard focus on the chosen period
        if (focusable) hit.addEventListener('keydown', e => {
          const to = {ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: last, Enter: i, ' ': i}[e.key];
          if (to == null || to < 0 || to > last) return;
          e.preventDefault(); selected = to;
          if (to < start || to >= start + span) start = Math.max(0, Math.min(last + 1 - span, to < start ? to : to - span + 1));
          render(true);
        });
        c.g.append(hit);
      });
    }
    function cursor(c, top, bottom) { c.line(xOf(selected), top, xOf(selected), bottom, 'qb-cursor'); }
    function dateTicks(c, yy) {
      const idx = visible(), every = Math.max(1, Math.ceil(idx.length / (mobile ? 3 : 6)));
      idx.forEach((i, k) => {
        const lastK = idx.length - 1;
        if (k === 0 || k === lastK || (k % every === 0 && lastK - k >= every * 0.75))
          c.label(xOf(i), yy, gran === 'week' ? G().tick(rowsOf()[i]) + (nameOf(i).endsWith('*') ? '*' : '') : nameOf(i),
            k === lastK ? 'end' : k === 0 ? 'start' : 'middle');
      });
    }

    function renderBrush() {
      const rows = rowsOf(), n = rows.length, BW = W, BH = 54, bl = 6, br = BW - 6;
      const bx = i => bl + (br - bl) * (i + 0.5) / n;                 // each period owns 1/n of the strip, so both edges stay inside
      const g = svg('svg', {viewBox: `0 0 ${BW} ${BH}`, class: 'qb-brush-svg', 'aria-hidden': 'true'});
      let prior = null;
      rows.forEach((r, i) => {
        const v = share(r, 'bear');
        if (v == null) { prior = null; return; }
        if (prior != null) g.append(svg('line', {x1: bx(i - 1), y1: 46 - prior * 0.4, x2: bx(i), y2: 46 - v * 0.4, class: 'qb-brush-line'}));
        prior = v;
      });
      const half = (br - bl) / n / 2;
      const x0 = bx(start) - half, x1 = bx(start + span - 1) + half;
      g.append(svg('rect', {x: bl - half, y: 2, width: x0 - (bl - half), height: BH - 4, class: 'qb-brush-shade'}),
        svg('rect', {x: x1, y: 2, width: (br + half) - x1, height: BH - 4, class: 'qb-brush-shade'}));
      const frame = svg('rect', {x: x0, y: 2, width: x1 - x0, height: BH - 4, rx: 4, class: 'qb-brush-frame'});
      const edge = side => svg('rect', {x: (side ? x1 : x0) - 5, y: 10, width: 10, height: BH - 20, rx: 3, class: 'qb-brush-edge'});
      g.append(frame, edge(0), edge(1));
      brushPlot.replaceChildren(g);
      brushText.textContent = `${nameOf(start)} — ${nameOf(start + span - 1)} · ${span} ${G().word}` + (english && span !== 1 ? 's' : '');
      brushPlot.setAttribute('tabindex', '0'); brushPlot.setAttribute('role', 'slider');
      brushPlot.setAttribute('aria-label', t('时间窗口', 'Time window'));
      brushPlot.setAttribute('aria-valuetext', brushText.textContent);
      brushPlot.setAttribute('aria-valuemin', '0'); brushPlot.setAttribute('aria-valuemax', String(n - span)); brushPlot.setAttribute('aria-valuenow', String(start));
    }
    // dragging the strip: the frame body moves the window, an edge resizes it, a press outside centres the window there
    let drag = null;
    function pointIndex(e) {
      const box = brushPlot.getBoundingClientRect ? brushPlot.getBoundingClientRect() : {left: 0, width: W};
      const n = rowsOf().length, frac = Math.max(0, Math.min(1, (e.clientX - box.left) / Math.max(1, box.width)));
      return {at: frac * n - 0.5, perPx: n / Math.max(1, box.width), width: box.width};      // in period units, as the strip is drawn
    }
    brushPlot.addEventListener('pointerdown', e => {
      const p = pointIndex(e), edgeTol = 12 * p.perPx;
      const lo = start - 0.5, hi = start + span - 0.5;
      let mode = 'move';
      if (Math.abs(p.at - lo) <= edgeTol) mode = 'left';
      else if (Math.abs(p.at - hi) <= edgeTol) mode = 'right';
      else if (p.at < lo || p.at > hi) { setWindow(p.at - span / 2 + 0.5, span); }
      drag = {mode, x: e.clientX, start, span, perPx: p.perPx};
      if (brushPlot.setPointerCapture && e.pointerId != null) brushPlot.setPointerCapture(e.pointerId);
      e.preventDefault();
    });
    brushPlot.addEventListener('pointermove', e => {
      if (!drag) return;
      const d = (e.clientX - drag.x) * drag.perPx;
      if (drag.mode === 'move') setWindow(drag.start + d, drag.span);
      else if (drag.mode === 'left') setWindow(drag.start + d, drag.span - d);
      else setWindow(drag.start, drag.span + d);
    });
    const end = () => { drag = null; };
    brushPlot.addEventListener('pointerup', end); brushPlot.addEventListener('pointercancel', end);
    brushPlot.addEventListener('keydown', e => {
      const n = rowsOf().length, big = Math.max(1, Math.floor(span / 2));
      const act = {ArrowLeft: () => shift(-1), ArrowRight: () => shift(1), PageUp: () => shift(-big), PageDown: () => shift(big),
        Home: () => setWindow(0, span), End: () => setWindow(n - span, span), '-': () => setWindow(start, span - 1), '+': () => setWindow(start, span + 1), '=': () => setWindow(start, span + 1)}[e.key];
      if (act) { e.preventDefault(); act(); }
    });

    function render(refocus = false) {
      const rows = rowsOf(), g = G(), r = rows[selected], n = eligible(r), prev = selected > 0 ? rows[selected - 1] : null;
      const has = share(r, 'bear') != null;
      pick.selectedIndex = selected;
      spanPick.replaceChildren(...[...spanPick.children].filter(o => !o.dataset.custom));
      let spanIdx = [...spanPick.children].findIndex(o => Number(o.value) === span);
      if (spanIdx < 0) {                                                                    // a length set by dragging an edge
        const o = el('option', '', t(`自定义 ${span} ${g.word}`, `custom ${span} ${g.word}s`)); o.value = String(span); o.dataset.custom = '1';
        spanPick.append(o); spanIdx = spanPick.children.length - 1;
      }
      spanPick.selectedIndex = spanIdx;
      for (const k in priceButtons) priceButtons[k].setAttribute('aria-pressed', String(k === priceMode));
      metrics.replaceChildren();
      const add = (name, value, cls = '') => { const d = el('div'), v = el('strong', cls + (value.length > 12 ? ' qb-long' : ''), value); d.append(el('small', '', name), v); metrics.append(d); return v; };
      const note = (v, on, text = t('阶段值', 'staged')) => { if (on) v.append(el('small', 'qb-thin-note', text)); };   // a small tag, so the number stays on one line
      note(add(t('看空占比', 'Bearish share') + ' · ' + nameOf(selected), has ? pct(share(r, 'bear')) : missingText(r), 'qb-hot'), has && partial(r));
      const ratio = add(t('看空人数 / 有效作者数', 'Bearish / eligible authors'), `${r.bear} / ${n}`);
      if (n > 0 && n < 5) ratio.append(el('small', 'qb-thin-note', t('样本极小', 'tiny sample')));   // 1 / 1 is 100 %, but from one author
      if (gran === 'week' && r.posts_to_classify != null && r.planned_hours)
        add(t('分类进度', 'Classification'), t(`已分类 ${r.posts_classified}/${r.posts_to_classify} · 有效作者 ${n}`, `classified ${r.posts_classified}/${r.posts_to_classify} · eligible authors ${n}`)
          + (r.classification_failed ? t(` · 分类失败 ${r.classification_failed}`, ` · failures ${r.classification_failed}`) : ''));
      if (gran === 'week' && r.planned_hours != null)
        note(add(t('本周抽样', 'Sampled this week'), r.planned_hours ? t(`${r.planned_days} 天 · ${r.planned_hours} 小时`, `${r.planned_days} d · ${r.planned_hours} h`) : t('未抽样', 'not sampled')),
          filled(r), t('补抽', 'fill'));
      add(t('上期占比', 'Previous period') + (prev ? ' · ' + nameOf(selected - 1) : ''), prev ? pct(share(prev, 'bear')) : '—');
      note(add(g.prev, pp(change(rows, selected)), 'qb-hot'), change(rows, selected) != null && staged(rows, selected));
      add(t('收盘价', 'Close') + ' · ' + (r.priceDate || '—'), r.close == null ? '—' : '$' + r.close.toFixed(2));
      add(t('收盘涨跌（较上期）', 'Close move (vs previous)'), signed(move(rows, selected)));
      if (r.bear_likes != null) {
        add(t('长文看空占比', 'Long-post bearish share'), pct(longShare(r)) + ` · ${r.long_bear} / ${r.long_bull + r.long_bear + r.long_neutral}`);
        add(t('点赞加权看空占比', 'Like-weighted bearish share'), pct(likeShare(r)));
        add(t('看多 / 看空帖（点赞）', 'Bullish / bearish posts (likes)'), `${r.bull_posts} / ${r.bear_posts} (${r.bull_likes} / ${r.bear_likes})`);
      }
      counts.textContent = t(`${nameOf(selected)}：看多 ${r.bull} · 看空 ${r.bear} · 中性 ${r.neutral} · 排除 ${r.unknown}（共 ${r.bull + r.bear + r.neutral + r.unknown} 票）`,
        `${nameOf(selected)}: bullish ${r.bull} · bearish ${r.bear} · neutral ${r.neutral} · excluded ${r.unknown} (${r.bull + r.bear + r.neutral + r.unknown} votes)`);
      const idx = visible();

      // 1. bearish share: the axis top follows the window, in steps of 25 %
      const bears = rows.map(q => share(q, 'bear')), bulls = rows.map(q => share(q, 'bull'));
      const longs = rows.map(longShare), liked = rows.map(likeShare);
      const shown = idx.map(i => bears[i]).concat(bullBox.checked ? idx.map(i => bulls[i]) : [], longBox.checked ? idx.map(i => longs[i]) : [],
        likeBox.checked ? idx.map(i => liked[i]) : []).filter(v => v != null);
      const top = Math.min(100, Math.max(25, Math.ceil(Math.max(0, ...shown) / 25) * 25));
      const s = chart(shareCard, 190, t('看空占比', 'Bearish share')), ys = v => 160 - v / top * 136;
      for (let tk = 0; tk <= top; tk += 25) { s.line(L, ys(tk), right, ys(tk), 'qb-grid'); s.label(L - 8, ys(tk) + 4, tk + '%', 'end'); }
      cursor(s, 18, 164);
      if (bullBox.checked) trace(s, bulls, ys, 'qb-bull', 2.4);
      if (longBox.checked) trace(s, longs, ys, 'qb-long', 2.4);
      if (likeBox.checked) trace(s, liked, ys, 'qb-liked', 2.4);
      trace(s, bears, ys, 'qb-bear', 3.8, i => partial(rows[i]));
      // missing weeks: a grey dash where nothing was sampled, a red cross for any other reason (never a circle: circles are data)
      idx.forEach(i => { if (bears[i] != null) return; const gap = rows[i].reason === 'NOT_SAMPLED' || (!rows[i].reason && rows[i].hours === 0);
        s.label(xOf(i), ys(0) + 14, gap ? '–' : '×', 'middle', 'qb-axis ' + (gap ? 'qb-gap' : 'qb-none')); });
      dateTicks(s, 184);
      hits(s, 14, 156, true);

      // 2. change in points, zero centred
      const changes = rows.map((_, i) => change(rows, i));
      const bound = Math.max(10, Math.ceil(Math.max(...idx.map(i => Math.abs(changes[i] || 0))) / 10) * 10);
      const c = chart(changeCard, 150, g.prev), zero = 70, half = 54;
      c.line(L, zero, right, zero, 'qb-zero'); c.label(L - 8, zero + 4, '0', 'end');
      c.line(L, zero - half, right, zero - half, 'qb-grid'); c.line(L, zero + half, right, zero + half, 'qb-grid');
      c.label(L - 8, zero - half + 4, '+' + bound, 'end'); c.label(L - 8, zero + half + 4, '-' + bound, 'end');
      cursor(c, 10, 130);
      const bw = Math.max(3, Math.min(22, (right - L) / Math.max(span, 1) * 0.6));
      idx.forEach(i => {
        const d = changes[i];
        if (d == null) return;
        const dy = d / bound * half;
        c.g.append(svg('rect', {x: xOf(i) - bw / 2, y: Math.min(zero, zero - dy), width: bw, height: Math.max(1, Math.abs(dy)), class: (d > 0 ? 'qb-rise' : d < 0 ? 'qb-fall' : 'qb-flat') + (staged(rows, i) ? ' qb-staged' : '')}));
      });
      dateTicks(c, 145);
      hits(c, 8, 128, false);

      // 3. price: move since the first period in the window that has a close (default), or the close on a fitted axis
      const p = chart(priceCard, 190, t('QQQ 价格', 'QQQ price'));
      const base = idx.map(i => rows[i].close).find(Number.isFinite);
      priceCard.name.textContent = priceMode === 'move'
        ? t(`QQQ 相对 ${base == null ? '—' : nameOf(idx.find(i => Number.isFinite(rows[i].close)))} 的涨跌 %`, `QQQ move since ${base == null ? '—' : nameOf(idx.find(i => Number.isFinite(rows[i].close)))} %`)
        : t('QQQ 未复权展示收盘价 · 美元', 'QQQ unadjusted display close · USD');
      const vals = rows.map(q => !Number.isFinite(q.close) ? null : priceMode === 'move' ? 100 * (q.close / base - 1) : q.close);
      const inWin = idx.map(i => vals[i]).filter(v => v != null);
      if (inWin.length) {
        let lo = Math.min(...inWin), hi = Math.max(...inWin);
        if (priceMode === 'move') { lo = Math.min(lo, 0); hi = Math.max(hi, 0); }
        const tk = ticks(lo, hi, 4), a = tk[0], b = tk[tk.length - 1], yp = v => 160 - (v - a) / (b - a || 1) * 136;
        for (const v of tk) {
          p.line(L, yp(v), right, yp(v), priceMode === 'move' && v === 0 ? 'qb-zero' : 'qb-grid');
          p.label(L - 8, yp(v) + 4, priceMode === 'move' ? (v > 0 ? '+' : '') + Number(v.toFixed(1)) + '%' : String(Number(v.toFixed(0))), 'end');
        }
        cursor(p, 18, 164);
        if (priceMode === 'move') {                         // shade above / below the start so the direction reads at a glance
          let prior = null;
          idx.forEach(i => {
            const v = vals[i];
            if (v == null) { prior = null; return; }
            if (prior != null) p.g.append(svg('polygon', {points: `${xOf(i - 1)},${yp(0)} ${xOf(i - 1)},${yp(prior)} ${xOf(i)},${yp(v)} ${xOf(i)},${yp(0)}`,
              class: prior + v >= 0 ? 'qb-up-area' : 'qb-down-area'}));
            prior = v;
          });
        }
        trace(p, vals, yp, 'qb-price', 2.3);
      } else {
        p.label(L, 90, t('窗口内没有可配对的收盘价', 'No close to pair in this window'), 'start');
        cursor(p, 18, 164);
      }
      dateTicks(p, 184);
      hits(p, 14, 156, false);

      renderBrush();
      if (refocus) { const f = shareCard.plot.children[0].querySelector('[tabindex="0"]'); if (f) f.focus({preventScroll: true}); }
    }
    pick.addEventListener('change', () => {
      selected = pick.selectedIndex;
      if (selected < start || selected >= start + span) start = Math.max(0, Math.min(rowsOf().length - span, selected - span + 1));
      render();
    });
    spanPick.addEventListener('change', () => { const n = Number(spanPick.value); setWindow(Math.min(start, rowsOf().length - n), n); render(); });
    bullBox.addEventListener('change', () => render());
    longBox.addEventListener('change', () => render());
    likeBox.addEventListener('change', () => render());
    fill();
    render();
    return box;
  }
  window.qqqBearHistory = {mount, share, change, move, ticks, longShare, likeShare, partial, staged, filled};
})();
