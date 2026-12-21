'use strict';

const STRATEGIES = [
  { id: 'laowang', name: '老王技術面', desc: '站上月線、短均多頭、KD 黃金交叉方向' },
  { id: 'breakout', name: '爆量突破', desc: '量比 ≥ 1.5 且收盤突破前 20 日高點' },
  { id: 'trust_adopt', name: '投信認養', desc: '投信連續買超 ≥ 3 個交易日' },
  { id: 'foreign_trust', name: '土洋同買', desc: '外資與投信同日買超' },
  { id: 'three_rates', name: '三率三升', desc: '毛利率、營業利益率、淨利率較前一季上升，且營業利益率 > 0、營收年增 > 0' },
  { id: 'low_base_yield', name: '低基期高殖利率', desc: '殖利率 ≥ 4%、本益比 0–15、股價淨值比 ≤ 1.5' },
  { id: 'floor_bounce', name: '地板抄底', desc: '收盤跌破地板價（歷史偏離月線 95%/98% 百分位門檻）且成交量 ≥ 前 20 日均量 2 倍；僅涵蓋技術指標範圍' },
];
const STRATEGY_NAME = Object.fromEntries(STRATEGIES.map(s => [s.id, s.name]));

const CUSTOM = [
  { id: 'above_ma20', name: '站上 20MA', test: s => s.tech && s.close > s.tech.ma20 },
  { id: 'above_ma60', name: '站上 60MA', test: s => s.tech && s.tech.ma60 != null && s.close > s.tech.ma60 },
  { id: 'ma_bull', name: '均線多頭排列', test: s => s.tech && s.tech.ma60 != null && s.tech.ma5 > s.tech.ma10 && s.tech.ma10 > s.tech.ma20 && s.tech.ma20 > s.tech.ma60 },
  { id: 'vol15', name: '量比 > 1.5', test: s => s.tech && s.tech.vol_ratio != null && s.tech.vol_ratio > 1.5 },
  { id: 'kd_gold', name: 'KD 黃金交叉方向 (K>D)', test: s => s.tech && s.tech.k != null && s.tech.k > s.tech.d },
  { id: 'macd_pos', name: 'MACD 柱狀體 > 0', test: s => s.tech && s.tech.macd_hist != null && s.tech.macd_hist > 0 },
  { id: 'bias_ok', name: '20MA 乖離 < 10%', test: s => s.tech && s.tech.bias20 != null && Math.abs(s.tech.bias20) < 10 },
  { id: 'foreign_buy', name: '外資買超', test: s => s.institutional && s.institutional.foreign > 0 },
  { id: 'trust_buy', name: '投信買超', test: s => s.institutional && s.institutional.trust > 0 },
  { id: 'trust_streak3', name: '投信連買 ≥ 3 日', test: s => s.institutional && (s.institutional.trust_streak || 0) >= 3 },
  { id: 'rev_yoy_pos', name: '營收年增 > 0', test: s => s.revenue && s.revenue.yoy != null && s.revenue.yoy > 0 },
  { id: 'rev_yoy20', name: '營收年增 > 20%', test: s => s.revenue && s.revenue.yoy != null && s.revenue.yoy > 20 },
  { id: 'op_margin_pos', name: '營業利益率 > 0', test: s => s.financial && s.financial.op_margin != null && s.financial.op_margin > 0 },
  { id: 'pe15', name: '本益比 < 15', test: s => s.pe != null && s.pe > 0 && s.pe < 15 },
  { id: 'yield4', name: '殖利率 > 4%', test: s => s.dividend_yield != null && s.dividend_yield > 4 },
  { id: 'large50', name: '千張大戶持股 > 50%', test: s => s.holders && s.holders.large_pct != null && s.holders.large_pct > 50 },
];

const state = { data: null, strategies: new Set(), custom: new Set(), query: '', sort: 'score', shown: 50 };
const $ = id => document.getElementById(id);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (v, digits = 2) => (v == null || Number.isNaN(v)) ? '未取得' : Number(v).toLocaleString('zh-TW', { minimumFractionDigits: digits, maximumFractionDigits: digits });
const pct = (v, digits = 2) => (v == null || Number.isNaN(v)) ? '未取得' : `${v > 0 ? '+' : ''}${num(v, digits)}%`;
const lots = shares => shares == null ? '未取得' : `${shares > 0 ? '+' : ''}${Math.round(shares / 1000).toLocaleString('zh-TW')}`;
const money = v => {
  if (v == null) return '未取得';
  if (Math.abs(v) >= 1e8) return `${num(v / 1e8, 1)} 億`;
  if (Math.abs(v) >= 1e4) return `${num(v / 1e4, 0)} 萬`;
  return num(v, 0);
};
const dirClass = v => v == null || v === 0 ? 'flat' : (v > 0 ? 'up' : 'down');

async function load() {
  try {
    const res = await fetch('data/latest.json', { cache: 'no-cache' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    state.data = await res.json();
    renderAll();
  } catch (err) {
    $('conclusionText').textContent = `資料載入失敗（${err.message}）。請稍後重新整理；若持續失敗，代表最新資料檔尚未產生或部署未完成。`;
    $('dataBadge').textContent = '資料未載入';
  }
}

function renderAll() {
  const { meta, market, stocks } = state.data;
  const ms = meta.market_status;
  $('dataBadge').textContent = `資料日期 ${meta.data_date}` +
    (ms && ms.is_holiday ? `（今日休市${ms.reason ? '：' + ms.reason : ''}）` : '');
  const b = market.breadth;
  const topSector = market.sectors[0];
  $('conclusionText').textContent =
    `${meta.data_date} 盤後：加權指數 ${market.taiex == null ? '未取得' : num(market.taiex)}` +
    `${market.taiex_change == null ? '' : `（${market.taiex_change > 0 ? '+' : ''}${num(market.taiex_change)}）`}，` +
    `上市櫃普通股 ${stocks.length.toLocaleString('zh-TW')} 檔中上漲 ${b.up}、下跌 ${b.down}、平盤 ${b.flat}；` +
    `成交金額最大類股為${topSector ? topSector.industry : '未取得'}。以下策略標籤與分數為固定規則計算，僅供研究參考。`;
  $('kpiGrid').innerHTML = [
    ['加權指數', market.taiex == null ? '未取得' : num(market.taiex), market.taiex_change],
    ['上漲 / 下跌', `${b.up} / ${b.down}`, null],
    ['全市場成交金額', money(market.total_value), null],
    ['技術指標涵蓋', `${meta.coverage.tech_stocks} 檔`, null],
    ['法人資料涵蓋', `${meta.coverage.institutional_stocks} 檔`, null],
    ['資料更新時間', meta.generated_at.replace('T', ' ').slice(0, 16), null],
  ].map(([label, value, delta]) => `<div class="kpi"><div class="label">${esc(label)}</div><div class="value ${delta == null ? '' : dirClass(delta)}">${esc(value)}</div></div>`).join('');
  const v = meta.validation;
  $('coverageText').textContent = `涵蓋範圍：${meta.coverage.note}` +
    (v ? (v.status === '通過'
      ? ` 更新後自動核對通過（資料日 ${v.data_date}、${v.stocks} 檔、自選股齊全）。`
      : ` ⚠ 更新後自動核對異常：${(v.problems || []).join('；')}`) : '');
  renderWatchlist();
  renderSectors();
  renderChips();
  renderCustom();
  renderResults();
  renderSources();
}

function stockByCode(code) {
  return state.data.stocks.find(s => s.code === code);
}

function renderWatchlist() {
  $('watchGrid').innerHTML = state.data.meta.watchlist.map(w => {
    const s = stockByCode(w.code);
    if (!s) return `<div class="watch-card"><div class="name">${esc(w.code)} ${esc(w.name)}</div><div class="muted">未取得資料</div></div>`;
    return `<button class="watch-card" type="button" data-code="${esc(s.code)}">
      <div class="name">${esc(s.code)} ${esc(s.name)}</div>
      <div class="price ${dirClass(s.change_pct)}">${num(s.close)}</div>
      <div class="${dirClass(s.change_pct)}">${pct(s.change_pct)}</div>
      <div class="muted small">綜合分 ${s.scores.total == null ? '未取得' : num(s.scores.total, 0)} · ${s.strategies.map(id => STRATEGY_NAME[id]).join('、') || '無策略標籤'}</div>
    </button>`;
  }).join('');
  $('watchGrid').querySelectorAll('[data-code]').forEach(el =>
    el.addEventListener('click', () => openDetail(el.dataset.code)));
}

function renderSectors() {
  const max = Math.max(...state.data.market.sectors.map(s => s.value_share), 0.01);
  $('sectorList').innerHTML = state.data.market.sectors.slice(0, 12).map(s => `
    <div class="sector-row">
      <span>${esc(s.industry)}</span>
      <div class="sector-bar"><div style="width:${(s.value_share / max * 100).toFixed(1)}%"></div></div>
      <span>${num(s.value_share, 1)}% · <span class="${dirClass(s.avg_change_pct)}">${pct(s.avg_change_pct)}</span></span>
    </div>`).join('');
}

function renderChips() {
  const counts = state.data.market.strategy_counts || {};
  $('strategyChips').innerHTML = STRATEGIES.map(s =>
    `<button class="chip" type="button" data-strategy="${s.id}" title="${esc(s.desc)}" aria-pressed="${state.strategies.has(s.id)}">${esc(s.name)}<span class="count">${counts[s.id] ?? 0}</span></button>`).join('');
  $('strategyChips').querySelectorAll('[data-strategy]').forEach(el =>
    el.addEventListener('click', () => {
      const id = el.dataset.strategy;
      state.strategies.has(id) ? state.strategies.delete(id) : state.strategies.add(id);
      el.setAttribute('aria-pressed', String(state.strategies.has(id)));
      state.shown = 50;
      renderResults();
    }));
}

function renderCustom() {
  $('customChecks').innerHTML = CUSTOM.map(c =>
    `<label><input type="checkbox" data-custom="${c.id}"> ${esc(c.name)}</label>`).join('');
  $('customChecks').querySelectorAll('[data-custom]').forEach(el =>
    el.addEventListener('change', () => {
      el.checked ? state.custom.add(el.dataset.custom) : state.custom.delete(el.dataset.custom);
      state.shown = 50;
      renderResults();
    }));
}

function filtered() {
  const q = state.query.trim().toLowerCase();
  let rows = state.data.stocks.filter(s => {
    if (q && !(s.code.toLowerCase().includes(q) || s.name.toLowerCase().includes(q))) return false;
    for (const id of state.strategies) if (!s.strategies.includes(id)) return false;
    for (const id of state.custom) {
      const cond = CUSTOM.find(c => c.id === id);
      if (!cond || !cond.test(s)) return false;
    }
    return true;
  });
  const key = {
    score: s => s.scores.total ?? -1,
    value: s => s.value ?? -1,
    change_pct: s => s.change_pct ?? -999,
    yield: s => s.dividend_yield ?? -1,
    revenue_yoy: s => s.revenue?.yoy ?? -9999,
  }[state.sort];
  rows.sort((a, b) => key(b) - key(a));
  return rows;
}

function renderResults() {
  const rows = filtered();
  const active = [...state.strategies].map(id => STRATEGY_NAME[id])
    .concat([...state.custom].map(id => CUSTOM.find(c => c.id === id)?.name).filter(Boolean));
  $('resultMeta').textContent = `符合 ${rows.length.toLocaleString('zh-TW')} 檔${active.length ? `（條件：${active.join(' ∩ ')}）` : '（未套用篩選，顯示全部）'}，目前顯示前 ${Math.min(state.shown, rows.length)} 檔。點列查看評分卡。`;
  $('resultBody').innerHTML = rows.slice(0, state.shown).map(s => `
    <tr data-code="${esc(s.code)}" tabindex="0">
      <td><strong>${esc(s.code)} ${esc(s.name)}</strong><br><span class="muted small">${esc(s.market)} · ${esc(s.industry || '產業未取得')}</span></td>
      <td>${num(s.close)}</td>
      <td class="${dirClass(s.change_pct)}">${pct(s.change_pct)}</td>
      <td>${money(s.value)}</td>
      <td class="${dirClass(s.institutional?.total)}">${lots(s.institutional?.total)}</td>
      <td class="${dirClass(s.revenue?.yoy)}">${pct(s.revenue?.yoy, 1)}</td>
      <td>${num(s.pe, 1)}</td>
      <td>${s.dividend_yield == null ? '未取得' : num(s.dividend_yield) + '%'}</td>
      <td><span class="score-pill">${s.scores.total == null ? '—' : num(s.scores.total, 0)}</span></td>
      <td style="white-space:normal;min-width:140px">${s.strategies.map(id => `<span class="tag">${esc(STRATEGY_NAME[id])}</span>`).join('') || '<span class="muted">—</span>'}</td>
    </tr>`).join('') || '<tr><td colspan="10" class="muted">沒有符合條件的股票；可放寬條件再試。</td></tr>';
  $('resultBody').querySelectorAll('[data-code]').forEach(el => {
    el.addEventListener('click', () => openDetail(el.dataset.code));
    el.addEventListener('keydown', e => { if (e.key === 'Enter') openDetail(el.dataset.code); });
  });
  $('moreBtn').hidden = rows.length <= state.shown;
}

function radarSvg(scores) {
  const dims = [['technical', '技術'], ['chips', '籌碼'], ['revenue', '營收'], ['valuation', '估值'], ['dividend', '股利']];
  const cx = 130, cy = 120, r = 82;
  const pt = (i, frac) => {
    const a = -Math.PI / 2 + i * 2 * Math.PI / 5;
    return [cx + r * frac * Math.cos(a), cy + r * frac * Math.sin(a)];
  };
  const ring = frac => dims.map((_, i) => pt(i, frac).map(v => v.toFixed(1)).join(',')).join(' ');
  const poly = dims.map(([key], i) => pt(i, Math.max(0, Math.min(100, scores[key] ?? 0)) / 100).map(v => v.toFixed(1)).join(',')).join(' ');
  const labels = dims.map(([key, label], i) => {
    const [x, y] = pt(i, 1.22);
    return `<text x="${x}" y="${y}" fill="#9fb0cf" font-size="13" text-anchor="middle">${label} ${scores[key] == null ? '未取得' : Math.round(scores[key])}</text>`;
  }).join('');
  return `<svg viewBox="0 0 260 240" width="260" height="240" role="img" aria-label="五維評分雷達圖">
    ${[0.25, 0.5, 0.75, 1].map(f => `<polygon points="${ring(f)}" fill="none" stroke="#26365c"/>`).join('')}
    <polygon points="${poly}" fill="rgba(77,163,255,.35)" stroke="#4da3ff" stroke-width="2"/>${labels}</svg>`;
}

function kv(label, value) { return `<div class="kv"><span>${esc(label)}</span><span>${value}</span></div>`; }

/* Daily K-line chart: candles = [[date, open, high, low, close, volume], ...]
   Taiwan convention: red up, green down. MA5 / MA20 lines, volume bars below. */
function drawKline(canvas, candles) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth || 680, H = 300;
  canvas.width = W * dpr; canvas.height = H * dpr;
  canvas.style.height = H + 'px';
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);
  const padL = 6, padR = 52, padT = 18;
  const priceH = 190, volTop = padT + priceH + 14, volH = 52;
  const plotW = W - padL - padR;
  const n = candles.length;
  const hi = Math.max(...candles.map(c => c[2])), lo = Math.min(...candles.map(c => c[3]));
  const span = (hi - lo) || 1;
  const y = p => padT + (hi - p) / span * priceH;
  const step = plotW / n, bw = Math.max(2, step * 0.62);
  const x = i => padL + step * (i + 0.5);
  const vmax = Math.max(...candles.map(c => c[5]), 1);
  ctx.font = '11px system-ui, sans-serif';
  // gridlines + price labels (high / mid / low)
  ctx.strokeStyle = 'rgba(120,140,180,.18)'; ctx.fillStyle = '#9fb0cf'; ctx.lineWidth = 1;
  [hi, (hi + lo) / 2, lo].forEach(p => {
    ctx.beginPath(); ctx.moveTo(padL, y(p)); ctx.lineTo(padL + plotW, y(p)); ctx.stroke();
    ctx.fillText(num(p), padL + plotW + 6, y(p) + 4);
  });
  // candles + volume
  candles.forEach((c, i) => {
    const up = c[4] >= c[1];
    const col = up ? '#e5484d' : '#30a46c';
    ctx.strokeStyle = col; ctx.fillStyle = col;
    ctx.beginPath(); ctx.moveTo(x(i), y(c[2])); ctx.lineTo(x(i), y(c[3])); ctx.stroke();
    const top = y(Math.max(c[1], c[4])), bot = y(Math.min(c[1], c[4]));
    ctx.fillRect(x(i) - bw / 2, top, bw, Math.max(1, bot - top));
    ctx.globalAlpha = 0.75;
    const vh = c[5] / vmax * volH;
    ctx.fillRect(x(i) - bw / 2, volTop + volH - vh, bw, vh);
    ctx.globalAlpha = 1;
  });
  // MA lines
  const maLine = (period, col) => {
    ctx.strokeStyle = col; ctx.lineWidth = 1.4; ctx.beginPath();
    let started = false;
    for (let i = period - 1; i < n; i++) {
      const m = candles.slice(i - period + 1, i + 1).reduce((a, c) => a + c[4], 0) / period;
      if (!started) { ctx.moveTo(x(i), y(m)); started = true; } else ctx.lineTo(x(i), y(m));
    }
    ctx.stroke(); ctx.lineWidth = 1;
  };
  maLine(5, '#f5d90a'); maLine(20, '#4da3ff');
  // legend + date range
  ctx.fillStyle = '#f5d90a'; ctx.fillText('— MA5', padL, 12);
  ctx.fillStyle = '#4da3ff'; ctx.fillText('— MA20', padL + 52, 12);
  ctx.fillStyle = '#9fb0cf';
  ctx.fillText(`高 ${num(hi)}　低 ${num(lo)}`, padL + 112, 12);
  ctx.fillText(String(candles[0][0] || ''), padL, H - 4);
  const lastDate = String(candles[n - 1][0] || '');
  ctx.fillText(lastDate, padL + plotW - ctx.measureText(lastDate).width, H - 4);
}

function openDetail(code) {
  const s = stockByCode(code);
  if (!s) return;
  const t = s.tech, inst = s.institutional, rev = s.revenue, fin = s.financial, h = s.holders;
  $('modalContent').innerHTML = `
    <h2 id="modalTitle">${esc(s.code)} ${esc(s.name)} <span class="muted small">${esc(s.market)} · ${esc(s.industry || '產業未取得')}</span></h2>
    <p>收盤 <strong>${num(s.close)}</strong> <span class="${dirClass(s.change_pct)}">${pct(s.change_pct)}</span>
       · 綜合分 <strong>${s.scores.total == null ? '未取得' : num(s.scores.total, 0)}</strong>
       · ${s.strategies.map(id => `<span class="tag">${esc(STRATEGY_NAME[id])}</span>`).join('') || '無策略標籤'}</p>
    <div class="kline-box"><h3>日 K 線（近 ${t?.candles?.length || 0} 個交易日）</h3>
      ${t?.candles?.length ? '<canvas id="klineCanvas" class="kline" role="img" aria-label="日K線圖"></canvas>'
        : '<p class="muted">K 線資料未取得（不在本次歷史價格涵蓋範圍）。</p>'}
    </div>
    <div class="radar-wrap">${radarSvg(s.scores)}</div>
    <div class="detail-grid">
      <div class="detail-box"><h3>技術面</h3>
        ${t ? kv('MA5 / MA10', `${num(t.ma5)} / ${num(t.ma10)}`) + kv('MA20 / MA60', `${num(t.ma20)} / ${num(t.ma60)}`)
          + kv('量比（對前 5 日均量）', num(t.vol_ratio)) + kv('KD', `K ${num(t.k, 1)} / D ${num(t.d, 1)}`)
          + kv('MACD 柱狀體', num(t.macd_hist, 3)) + kv('20MA 乖離', pct(t.bias20))
          + kv('支撐（20 日低）', num(t.support)) + kv('壓力（20 日高）', num(t.resistance))
          : '<p class="muted">技術指標未取得（不在本次歷史價格涵蓋範圍）。</p>'}
      </div>
      <div class="detail-box"><h3>地板抄底（搶短）</h3>
        ${t && t.floor95 != null ? kv('地板價 95% / 98%', `${num(t.floor95)} / ${num(t.floor98)}`)
          + kv('天花板價 95% / 98%', `${num(t.ceiling95)} / ${num(t.ceiling98)}`)
          + kv('偏離月線', pct(t.bias20))
          + kv('偏離歷史百分位', t.bias_percentile == null ? '未取得' : num(t.bias_percentile, 1) + '%')
          + kv('量比（對前 20 日均量）', num(t.vol_ratio20))
          + kv('訊號', t.floor_signal ? esc(t.floor_signal)
              : (t.floor_below ? `已跌破地板 ${t.floor_below}%，量能未達 2 倍` : '未跌破地板'))
          + '<p class="muted small">SOP 提示：資金分 10 份；隔日殺低爆量以第一份（10%）搶反彈，第三天開高上漲無力獲利了結，第三天再殺低爆量才以第二份（20%）再搶。僅供研究提示，不自動下單；小型股、掏空或假帳個股請避開。</p>'
          : '<p class="muted">地板/天花板價未取得（不在技術指標涵蓋範圍或歷史資料不足）。</p>'}
      </div>
      <div class="detail-box"><h3>籌碼面</h3>
        ${inst ? kv('外資買賣超（張）', lots(inst.foreign)) + kv('投信買賣超（張）', lots(inst.trust))
          + kv('自營商買賣超（張）', lots(inst.dealer)) + kv('三大法人合計（張）', lots(inst.total))
          + kv('投信連買天數', inst.trust_streak == null ? '未取得' : `${inst.trust_streak} 日`)
          + kv('法人資料日期', esc(inst.date || '未取得'))
          : '<p class="muted">法人資料未取得。</p>'}
        ${h ? kv('千張大戶持股', h.large_pct == null ? '未取得' : num(h.large_pct) + '%')
          + kv('散戶（1 張以下）持股', h.retail_pct == null ? '未取得' : num(h.retail_pct) + '%')
          + kv('集保資料日期', esc(h.date || '未取得')) : kv('集保持股', '未取得')}
      </div>
      <div class="detail-box"><h3>營收與財報</h3>
        ${rev ? kv('月營收月份', esc(rev.month || '未取得')) + kv('營收年增', pct(rev.yoy, 1))
          + kv('營收月增', pct(rev.mom, 1)) + kv('累計營收年增', pct(rev.cum_yoy, 1))
          : '<p class="muted">月營收未取得。</p>'}
        ${fin ? kv('財報期間', esc(fin.period || '未取得')) + kv('毛利率', fin.gross_margin == null ? '未取得' : num(fin.gross_margin) + '%')
          + kv('營業利益率', fin.op_margin == null ? '未取得' : num(fin.op_margin) + '%')
          + kv('淨利率', fin.net_margin == null ? '未取得' : num(fin.net_margin) + '%')
          + kv('EPS（累計）', num(fin.eps)) : kv('財報三率', '未取得')}
      </div>
      <div class="detail-box"><h3>估值與股利</h3>
        ${kv('本益比', num(s.pe, 1))}${kv('股價淨值比', num(s.pb))}${kv('殖利率', s.dividend_yield == null ? '未取得' : num(s.dividend_yield) + '%')}
        ${kv('成交金額', money(s.value))}${kv('成交量（張）', s.volume == null ? '未取得' : Math.round(s.volume / 1000).toLocaleString('zh-TW'))}
        ${s.dividend_history?.length ? '<h3 style="margin-top:12px">歷年股利（自選股）</h3>' + s.dividend_history.map(d =>
          kv(esc(d.year), `現金 ${num(d.cash)} / 股票 ${num(d.stock)}`)).join('') : ''}
      </div>
    </div>
    <p class="muted small">分數為固定規則計算（0–100），缺資料的維度標示「未取得」且不以假資料補齊；綜合分為可用維度平均。僅供研究參考，非投資建議。</p>`;
  $('modalBackdrop').hidden = false;
  if (t?.candles?.length) drawKline($('klineCanvas'), t.candles);
  $('modalClose').focus();
}

function renderSources() {
  $('sourceList').innerHTML = state.data.meta.sources.map(s =>
    `<li>${esc(s.name)}：${esc(s.status)}${s.date ? `（資料日期 ${esc(s.date)}）` : ''}${s.rows != null ? `，${s.rows.toLocaleString('zh-TW')} 筆` : ''} — <a href="${esc(s.url)}" target="_blank" rel="noopener">來源連結</a></li>`).join('');
  $('noteList').innerHTML = state.data.meta.notes.map(n => `<li>${esc(n)}</li>`).join('');
}

$('searchInput').addEventListener('input', e => { state.query = e.target.value; state.shown = 50; renderResults(); });
$('sortSelect').addEventListener('change', e => { state.sort = e.target.value; renderResults(); });
$('clearBtn').addEventListener('click', () => {
  state.strategies.clear(); state.custom.clear(); state.query = ''; state.shown = 50;
  $('searchInput').value = '';
  document.querySelectorAll('[data-custom]').forEach(el => { el.checked = false; });
  renderChips(); renderResults();
});
$('moreBtn').addEventListener('click', () => { state.shown += 100; renderResults(); });
$('modalClose').addEventListener('click', () => { $('modalBackdrop').hidden = true; });
$('modalBackdrop').addEventListener('click', e => { if (e.target === e.currentTarget) $('modalBackdrop').hidden = true; });
document.addEventListener('keydown', e => { if (e.key === 'Escape') $('modalBackdrop').hidden = true; });

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => navigator.serviceWorker.register('sw.js').catch(() => {}));
}
load();
