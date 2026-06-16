// Synthetic fund-document generator (Option A, M1).
// 12 fictional managers × 9 monthly factsheets + 12 capital-account statements → 120 PDFs,
// plus .eml estimate emails and CSV extras. Every document is internally consistent:
// the printed YTD equals the compounded displayed months (the arithmetic-verification
// layer depends on this), and each factsheet's latest month is an *estimate* that the
// following month's factsheet finalizes (estimate→final supersede story).
import { chromium } from 'playwright';
import seedrandom from 'seedrandom';
import fs from 'node:fs';
import path from 'node:path';

const OUT = path.resolve(import.meta.dirname, '../../sample-data/generated');
const PDF_DIR = path.join(OUT, 'pdfs');
const EXTRA_DIR = path.join(OUT, 'extras');
fs.mkdirSync(PDF_DIR, { recursive: true });
fs.mkdirSync(EXTRA_DIR, { recursive: true });

// ── seeded RNG ────────────────────────────────────────────────────────────────
function makeRng(seed) {
  const u = seedrandom(seed);
  return {
    uniform: () => u(),
    normal: () => Math.sqrt(-2 * Math.log(1 - u())) * Math.cos(2 * Math.PI * u()),
    pick: (arr) => arr[Math.floor(u() * arr.length)],
    int: (lo, hi) => lo + Math.floor(u() * (hi - lo + 1)),
  };
}

// ── calendar helpers ──────────────────────────────────────────────────────────
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const ym = (y, m) => `${y}-${String(m).padStart(2, '0')}`;
function* monthRange(fromY, fromM, toY, toM) {
  let y = fromY, m = fromM;
  while (y < toY || (y === toY && m <= toM)) {
    yield [y, m];
    m++; if (m > 12) { m = 1; y++; }
  }
}

// ── market path (shared single factor) ────────────────────────────────────────
const MKT = new Map();
{
  const rng = makeRng('MKT-2026');
  for (const [y, m] of monthRange(2016, 1, 2026, 5)) MKT.set(ym(y, m), 0.007 + 0.04 * rng.normal());
}

// ── manager universe (brand tokens + strategy profiles + quirks) ──────────────
const STRAT = {
  'Equity Long/Short':      { ret: 0.09, vol: 0.10, beta: 0.45 },
  'Global Macro':           { ret: 0.08, vol: 0.09, beta: 0.10 },
  'Credit':                 { ret: 0.08, vol: 0.07, beta: 0.25 },
  'Event-Driven':           { ret: 0.07, vol: 0.07, beta: 0.35 },
  'Managed Futures (CTA)':  { ret: 0.07, vol: 0.13, beta: 0.00 },
  'Equity Market Neutral':  { ret: 0.06, vol: 0.04, beta: 0.05 },
  'Multi-Strategy':         { ret: 0.09, vol: 0.06, beta: 0.15 },
  'Relative Value':         { ret: 0.06, vol: 0.05, beta: 0.10 },
  'Statistical Arbitrage':  { ret: 0.07, vol: 0.05, beta: 0.02 },
  'Distressed Credit':      { ret: 0.09, vol: 0.08, beta: 0.20 },
};
const ADMINS = ['Citco Fund Services', 'SS&C GlobeOp', 'Apex Group', 'NAV Consulting', 'MUFG Investor Services'];
const AUDITORS = ['EY (Cayman)', 'KPMG (Cayman)', 'PwC (Cayman)', 'Deloitte (Cayman)', 'RSM US LLP'];
const PBS = ['Goldman Sachs & Morgan Stanley', 'J.P. Morgan & UBS', 'Morgan Stanley & BofA', 'Goldman Sachs & J.P. Morgan'];

const M = (o) => o;
const MANAGERS = [
  M({ id: 'm01', firm: 'Atlas Capital Management LP', fund: 'Atlas Global Opportunities Fund Ltd', cls: 'Class A', ccy: 'USD', strategy: 'Equity Long/Short', inc: [2019, 3], tpl: 'classic', table: 'grid', neg: 'minus', accent: '#1d3a5f' }),
  M({ id: 'm02', firm: 'Meridian Macro Advisors LLC', fund: 'Meridian Macro Fund LP', cls: 'Class I', ccy: 'USD', strategy: 'Global Macro', inc: [2020, 1], tpl: 'twocol', table: 'borderless', neg: 'paren', accent: '#7a2e2e' }),
  M({ id: 'm03', firm: 'Blackpoint Credit Partners', fund: 'Blackpoint Credit Opportunities Fund', cls: 'Class A', ccy: 'USD', strategy: 'Credit', inc: [2019, 6], tpl: 'classic', table: 'zebra', neg: 'paren', accent: '#243b2f', footnotey: true }),
  M({ id: 'm04', firm: 'Veridian Partners LP', fund: 'Veridian Event Partners Fund', cls: 'Class A', ccy: 'USD', strategy: 'Event-Driven', inc: [2021, 2], tpl: 'twocol', table: 'grid', neg: 'minus', accent: '#4a3566', missing: [2023, 10] }),
  M({ id: 'm05', firm: 'Northgate Systematic LLC', fund: 'Northgate Systematic Trend Fund', cls: 'Class B', ccy: 'USD', strategy: 'Managed Futures (CTA)', inc: [2018, 9], tpl: 'quant', table: 'grid', neg: 'minus', accent: '#0f4c4c' }),
  M({ id: 'm06', firm: 'Halcyon Quantitative Advisors', fund: 'Halcyon Market Neutral Fund Ltd', cls: 'Class A', ccy: 'USD', strategy: 'Equity Market Neutral', inc: [2020, 7], tpl: 'minimal', table: 'borderless', neg: 'minus', accent: '#333333' }),
  M({ id: 'm07', firm: 'Sovereign Alpha Management', fund: 'Sovereign Alpha Partners Fund', cls: 'Class A', ccy: 'USD', strategy: 'Multi-Strategy', inc: [2017, 4], tpl: 'classic', table: 'zebra', neg: 'paren', accent: '#5c4a1f', smooth: 0.55, override: { ret: 0.14, vol: 0.025, beta: 0.03 } }),
  M({ id: 'm08', firm: 'Cascadia Capital Group', fund: 'Cascadia Relative Value Fund LP', cls: 'Class I', ccy: 'USD', strategy: 'Relative Value', inc: [2021, 9], tpl: 'twocol', table: 'grid', neg: 'minus', accent: '#1f5c5c' }),
  M({ id: 'm09', firm: 'Pelham Asset Management Ltd', fund: 'Pelham Opportunities Offshore Fund', cls: 'Class A', ccy: 'EUR', strategy: 'Equity Long/Short', inc: [2020, 3], tpl: 'transposed', table: 'grid', neg: 'minus', accent: '#27415f' }),
  M({ id: 'm10', firm: 'Ironwood Credit Management', fund: 'Ironwood Distressed Credit Fund', cls: 'Class A', ccy: 'USD', strategy: 'Distressed Credit', inc: [2019, 11], tpl: 'classic', table: 'zebra', neg: 'paren', accent: '#5f2727' }),
  M({ id: 'm11', firm: 'Quantel Research LP', fund: 'Quantel Statistical Arbitrage Fund', cls: 'Class A', ccy: 'USD', strategy: 'Statistical Arbitrage', inc: [2018, 1], tpl: 'quant', table: 'borderless', neg: 'minus', accent: '#2d2d4d' }),
  M({ id: 'm12', firm: 'Granite Bay Advisors LLC', fund: 'Granite Bay Diversified Fund Ltd', cls: 'Class A', ccy: 'USD', strategy: 'Multi-Strategy', inc: [2016, 2], tpl: 'classic', table: 'grid', neg: 'minus', accent: '#3a3a3a' }),
];

// ── return series per manager ─────────────────────────────────────────────────
function buildSeries(mgr) {
  const p = mgr.override ?? STRAT[mgr.strategy];
  const rng = makeRng(`${mgr.id}:series`);
  const muMkt = 0.007;
  const muF = p.ret / 12;
  const alpha = muF - p.beta * muMkt;
  const idio = Math.sqrt(Math.max(p.vol ** 2 / 12 - (p.beta * 0.04) ** 2, 1e-6));
  const series = new Map(); // key ym -> decimal return (final/admin value), null = not reported
  let prev = 0;
  for (const [y, m] of monthRange(mgr.inc[0], mgr.inc[1], 2026, 5)) {
    let r = alpha + p.beta * MKT.get(ym(y, m)) + idio * rng.normal();
    if (mgr.smooth) r = mgr.smooth * prev + (1 - mgr.smooth) * r + alpha * 0.4; // reported smoothing (red-flag fixture)
    prev = r;
    series.set(ym(y, m), round4(r));
  }
  if (mgr.missing) series.set(ym(...mgr.missing), null); // gap month fixture
  return series;
}
const round4 = (x) => Math.round(x * 1e4) / 1e4; // display precision: 2dp of percent
const compound = (rs) => rs.reduce((a, r) => a * (1 + r), 1) - 1;

// estimate for a month = final + seeded jitter (so next month's sheet "finalizes" it)
function estimateFor(mgr, y, m) {
  const fin = SERIES.get(mgr.id).get(ym(y, m));
  if (fin == null) return null;
  const rng = makeRng(`${mgr.id}:est:${ym(y, m)}`);
  return round4(fin + (rng.uniform() - 0.5) * 0.002);
}

// view of the series as displayed in a factsheet dated asOf (estimate replaces final for asOf month)
function displayedSeries(mgr, asOfY, asOfM) {
  const s = new Map(SERIES.get(mgr.id));
  for (const k of [...s.keys()]) { const [y, m] = k.split('-').map(Number); if (y > asOfY || (y === asOfY && m > asOfM)) s.delete(k); }
  s.set(ym(asOfY, asOfM), estimateFor(mgr, asOfY, asOfM));
  return s;
}

// ── formatting ────────────────────────────────────────────────────────────────
function fmtPct(r, neg, { star = false, dagger = false } = {}) {
  if (r == null) return '—';
  const v = (Math.abs(r) * 100).toFixed(2);
  const marks = (star ? '*' : '') + (dagger ? '†' : '');
  if (r < 0) return neg === 'paren' ? `(${v})%${marks}` : `-${v}%${marks}`;
  return `${v}%${marks}`;
}
const fmtMoney = (musd, ccy) => `${ccy === 'EUR' ? '€' : '$'}${musd >= 1000 ? (musd / 1000).toFixed(1) + 'B' : Math.round(musd) + 'M'}`;

// ── stats from a displayed series ─────────────────────────────────────────────
function stats(s) {
  const rs = [...s.values()].filter((r) => r != null);
  const n = rs.length;
  const mean = rs.reduce((a, b) => a + b, 0) / n;
  const sd = Math.sqrt(rs.reduce((a, b) => a + (b - mean) ** 2, 0) / (n - 1));
  const vol = sd * Math.sqrt(12);
  const cagr = Math.pow(rs.reduce((a, r) => a * (1 + r), 1), 12 / n) - 1;
  const sharpe = (mean * 12 - 0.03) / vol;
  let peak = 1, w = 1, maxdd = 0;
  for (const r of rs) { w *= 1 + r; peak = Math.max(peak, w); maxdd = Math.min(maxdd, w / peak - 1); }
  const pos = rs.filter((r) => r > 0).length / n;
  return { n, vol, cagr, sharpe, maxdd, pos, best: Math.max(...rs), worst: Math.min(...rs) };
}

function ytdFor(s, year, asOfY, asOfM) {
  const lastM = year < asOfY ? 12 : asOfM;
  const rs = [];
  for (let m = 1; m <= lastM; m++) {
    if (!s.has(ym(year, m))) continue;
    const r = s.get(ym(year, m));
    if (r == null) return null; // gap year → YTD not printed (quirk)
    rs.push(r);
  }
  return rs.length ? round4(compound(rs)) : null;
}

// ── SVG helpers (logo + growth chart; image-free, text-layer safe) ────────────
function logoSvg(mgr) {
  const initials = mgr.firm.split(/\s+/).slice(0, 2).map((w) => w[0]).join('');
  const shape = { classic: `<circle cx="19" cy="19" r="17" fill="${mgr.accent}"/>`, twocol: `<rect x="3" y="3" width="32" height="32" rx="5" fill="${mgr.accent}"/>`, quant: `<polygon points="19,2 36,19 19,36 2,19" fill="${mgr.accent}"/>`, minimal: `<rect x="3" y="3" width="32" height="32" fill="${mgr.accent}"/>`, transposed: `<circle cx="19" cy="19" r="17" fill="${mgr.accent}"/>` }[mgr.tpl];
  return `<svg width="38" height="38" viewBox="0 0 38 38">${shape}<text x="19" y="24" font-size="13" font-family="Helvetica" fill="#fff" text-anchor="middle" font-weight="bold">${initials}</text></svg>`;
}
function chartSvg(s, accent) {
  const rs = [...s.entries()].filter(([, r]) => r != null).slice(-36);
  let w = 1000; const pts = [w];
  for (const [, r] of rs) { w *= 1 + r; pts.push(w); }
  const min = Math.min(...pts), max = Math.max(...pts), W = 560, H = 120;
  const xy = pts.map((v, i) => `${(i / (pts.length - 1)) * W},${H - ((v - min) / (max - min || 1)) * (H - 10) - 5}`).join(' ');
  return `<svg width="${W}" height="${H + 18}" viewBox="0 0 ${W} ${H + 18}">
    <polyline points="${xy}" fill="none" stroke="${accent}" stroke-width="2"/>
    <line x1="0" y1="${H}" x2="${W}" y2="${H}" stroke="#bbb" stroke-width="0.5"/>
    <text x="0" y="${H + 13}" font-size="8" fill="#888" font-family="Helvetica">Growth of ${'$'}1,000 — trailing ${rs.length} months (net)</text>
  </svg>`;
}

// ── grid HTML (normal + transposed) ───────────────────────────────────────────
function gridHtml(mgr, s, asOfY, asOfM) {
  const years = [...new Set([...s.keys()].map((k) => +k.slice(0, 4)))].sort((a, b) => b - a);
  const cellOpts = (y, m) => ({ star: y === asOfY && m === asOfM });
  const tableClass = `tbl ${mgr.table}`;
  if (mgr.tpl === 'transposed') {
    const ys = years.slice(0, 4).reverse();
    let h = `<table class="${tableClass}"><thead><tr><th></th>${ys.map((y) => `<th>${y}</th>`).join('')}</tr></thead><tbody>`;
    for (let m = 1; m <= 12; m++) h += `<tr><th>${MONTHS[m - 1]}</th>${ys.map((y) => `<td>${s.has(ym(y, m)) ? fmtPct(s.get(ym(y, m)), mgr.neg, cellOpts(y, m)) : ''}</td>`).join('')}</tr>`;
    h += `<tr class="ytd"><th>YTD</th>${ys.map((y) => `<td>${fmtPct(ytdFor(s, y, asOfY, asOfM), mgr.neg, { dagger: mgr.footnotey })}</td>`).join('')}</tbody></table>`;
    return h;
  }
  let h = `<table class="${tableClass}"><thead><tr><th></th>${MONTHS.map((mo) => `<th>${mo}</th>`).join('')}<th class="ytd">YTD</th></tr></thead><tbody>`;
  for (const y of years) {
    h += `<tr><th>${y}</th>`;
    for (let m = 1; m <= 12; m++) h += `<td>${s.has(ym(y, m)) ? fmtPct(s.get(ym(y, m)), mgr.neg, cellOpts(y, m)) : ''}</td>`;
    h += `<td class="ytd">${fmtPct(ytdFor(s, y, asOfY, asOfM), mgr.neg, { dagger: mgr.footnotey })}</td></tr>`;
  }
  return h + '</tbody></table>';
}

// ── factsheet HTML ────────────────────────────────────────────────────────────
const FONTS = { classic: `Georgia,'Times New Roman',serif`, twocol: `Helvetica,Arial,sans-serif`, quant: `'Courier New',monospace`, minimal: `Helvetica,Arial,sans-serif`, transposed: `Georgia,serif` };
function css(mgr) {
  const grid = { grid: `.tbl td,.tbl th{border:0.5px solid #c9c9c9}`, zebra: `.tbl tbody tr:nth-child(odd){background:#f2f0ec}.tbl td,.tbl th{border:none}`, borderless: `.tbl td,.tbl th{border:none}.tbl thead tr{border-bottom:1px solid #888}` }[mgr.table];
  return `
  @page { size: A4; margin: 14mm 13mm; }
  body { font-family:${FONTS[mgr.tpl]}; color:#1c1c1c; font-size:9.5px; margin:0; }
  h1 { font-size:17px; margin:0; color:${mgr.accent}; } h2 { font-size:11px; margin:14px 0 4px; color:${mgr.accent}; text-transform:uppercase; letter-spacing:0.06em; border-bottom:1px solid ${mgr.accent}; padding-bottom:2px; }
  .head { display:flex; align-items:center; gap:10px; } .head .meta{margin-left:auto;text-align:right;color:#555}
  .sub { color:#555; margin-top:2px; }
  .tbl { border-collapse:collapse; width:100%; margin-top:4px; } .tbl th { font-weight:bold; } .tbl td,.tbl th { padding:2.5px 4px; text-align:right; font-size:8.6px; } .tbl tbody th, .tbl thead th:first-child { text-align:left; } .tbl .ytd{font-weight:bold}
  ${grid}
  .cols { display:flex; gap:18px; } .cols > div { flex:1; }
  .kv { width:100%; border-collapse:collapse; } .kv td { padding:2px 4px; vertical-align:top; } .kv td:first-child { color:#555; width:46%; }
  .stats { display:flex; flex-wrap:wrap; gap:6px 18px; } .stats div b { display:block; font-size:12px; }
  .disc { color:#777; font-size:7.2px; margin-top:14px; line-height:1.35; border-top:0.5px solid #ccc; padding-top:6px; }
  .fn { color:#555; font-size:7.6px; margin-top:3px; }
  .break { break-inside: avoid; }`;
}
const COMMENT_POOL = [
  'Performance was driven primarily by {sector} positioning, with the book ending the month at {net}% net exposure.',
  'The portfolio benefited from {sector} dispersion; gross exposure averaged {gross}% over the period.',
  'We reduced risk into month-end given {macro}; liquidity across the book remains consistent with our mandate.',
  'Detractors were concentrated in {sector}; we view the drawdown as idiosyncratic and have maintained core positions.',
  'New positions were initiated in {sector}; we expect catalysts to materialize over the coming two quarters.',
];
const SECTORS = ['industrials', 'energy transition', 'financials', 'healthcare services', 'semiconductors', 'sovereign rates', 'structured credit', 'consumer'];
const MACROS = ['central-bank communication', 'quarter-end flows', 'elevated realized volatility', 'a heavy event calendar'];

function factsheetHtml(mgr, asOfY, asOfM, terms, aum) {
  const s = displayedSeries(mgr, asOfY, asOfM);
  const st = stats(s);
  const rng = makeRng(`${mgr.id}:txt:${ym(asOfY, asOfM)}`);
  const i1 = rng.int(0, COMMENT_POOL.length - 1);
  const i2 = (i1 + rng.int(1, COMMENT_POOL.length - 1)) % COMMENT_POOL.length; // distinct templates
  const commentary = [COMMENT_POOL[i1], COMMENT_POOL[i2]]
    .map((t) => t.replace('{sector}', rng.pick(SECTORS)).replace('{macro}', rng.pick(MACROS)).replace('{net}', rng.int(10, 60)).replace('{gross}', rng.int(120, 240)))
    .join(' ');
  const asOfLabel = `${MONTHS[asOfM - 1]} ${asOfY}`;
  const ytdNow = ytdFor(s, asOfY, asOfY, asOfM);
  const perf = `
    <h2>Performance — Net of Fees (${mgr.cls}, ${mgr.ccy})</h2>
    ${gridHtml(mgr, s, asOfY, asOfM)}
    <div class="fn">* ${asOfLabel} figure is an estimate, subject to final administrator NAV.${mgr.footnotey ? ' † YTD figures are unaudited.' : ''}</div>
    <div style="margin-top:8px">${chartSvg(s, mgr.accent)}</div>`;
  const statsBlock = `
    <h2>Risk Statistics (Since Inception)</h2>
    <div class="stats break">
      <div><b>${fmtPct(st.cagr, 'minus')}</b>Annualized Return</div>
      <div><b>${fmtPct(st.vol, 'minus')}</b>Annualized Volatility</div>
      <div><b>${st.sharpe.toFixed(2)}</b>Sharpe Ratio</div>
      <div><b>${fmtPct(st.maxdd, mgr.neg)}</b>Max Drawdown</div>
      <div><b>${Math.round(st.pos * 100)}%</b>Positive Months</div>
      <div><b>${fmtPct(st.best, 'minus')} / ${fmtPct(st.worst, mgr.neg)}</b>Best / Worst Month</div>
    </div>`;
  const termsBlock = `
    <h2>Key Terms</h2>
    <table class="kv break">
      <tr><td>Strategy</td><td>${mgr.strategy}</td></tr>
      <tr><td>Inception</td><td>${MONTHS[mgr.inc[1] - 1]} ${mgr.inc[0]}</td></tr>
      <tr><td>Fund AUM / Firm AUM</td><td>${fmtMoney(aum.fund, mgr.ccy)} / ${fmtMoney(aum.firm, mgr.ccy)}</td></tr>
      <tr><td>Management Fee</td><td>${terms.mgmt.toFixed(2)}% per annum</td></tr>
      <tr><td>${terms.incLabel}</td><td>${terms.inc}%${terms.hurdle ? ` over ${terms.hurdle}` : ''}, with high-water mark</td></tr>
      <tr><td>Subscriptions / Redemptions</td><td>Monthly / ${terms.redFreq}, ${terms.notice} days' written notice</td></tr>
      <tr><td>Lock-up</td><td>${terms.lockup ? `${terms.lockup} months (${terms.lockHard ? 'hard' : 'soft, 3% early-redemption fee'})` : 'None'}</td></tr>
      <tr><td>Gate</td><td>${terms.gate}% fund-level per redemption date</td></tr>
      <tr><td>Administrator</td><td>${terms.admin}</td></tr>
      <tr><td>Auditor</td><td>${terms.auditor}</td></tr>
      <tr><td>Prime Brokers</td><td>${terms.pb}</td></tr>
      <tr><td>Structure</td><td>Master-feeder; Cayman master, Cayman offshore feeder, Delaware LP onshore feeder</td></tr>
    </table>`;
  const commentBlock = `<h2>Manager Commentary</h2><p style="line-height:1.5">${commentary}</p>`;
  const body = mgr.tpl === 'twocol'
    ? `${perf}<div class="cols" style="margin-top:6px"><div>${statsBlock}${commentBlock}</div><div>${termsBlock}</div></div>`
    : `${perf}${statsBlock}${termsBlock}${commentBlock}`;
  return `<!doctype html><html><head><meta charset="utf-8"><style>${css(mgr)}</style></head><body>
    <div class="head">${logoSvg(mgr)}
      <div><h1>${mgr.fund}</h1><div class="sub">${mgr.firm} · ${mgr.strategy} · ${mgr.cls} (${mgr.ccy})</div></div>
      <div class="meta">Monthly Report<br><b>As of ${asOfLabel}</b><br>MTD ${fmtPct(s.get(ym(asOfY, asOfM)), mgr.neg, { star: true })} · YTD ${fmtPct(ytdNow, mgr.neg)}</div>
    </div>
    ${body}
    <div class="disc">CONFIDENTIAL — for the exclusive use of the intended recipient; not an offer to sell or a solicitation of an offer to buy any security. An investment in the Fund is speculative and involves a high degree of risk, including possible loss of principal. Performance figures are presented net of all fees and expenses for the share class indicated, are based in part on estimates provided by the Fund's administrator, and are subject to revision. Past performance is not indicative of future results. This document is generated synthetic sample data for software demonstration purposes; the firms, funds, and figures herein are fictional.</div>
  </body></html>`;
}

// ── capital account statement HTML ────────────────────────────────────────────
function statementHtml(mgr, terms, y, m) {
  const rng = makeRng(`${mgr.id}:stmt`);
  const beg = rng.int(4_000_000, 28_000_000);
  const r = SERIES.get(mgr.id).get(ym(y, m)) ?? 0;
  const pnl = beg * r;
  const mgmt = (beg * terms.mgmt) / 100 / 12;
  const incAcc = Math.max(0, pnl * (terms.inc / 100));
  const end = beg + pnl - mgmt - incAcc;
  const f = (x) => x.toLocaleString('en-US', { style: 'currency', currency: mgr.ccy, maximumFractionDigits: 0 });
  const row = (k, v, b = false) => `<tr${b ? ' style="font-weight:bold;border-top:1px solid #444"' : ''}><td>${k}</td><td style="text-align:right">${v}</td></tr>`;
  return `<!doctype html><html><head><meta charset="utf-8"><style>${css(mgr)} .kv td{padding:4px}</style></head><body>
    <div class="head">${logoSvg(mgr)}<div><h1>Capital Account Statement</h1><div class="sub">${mgr.fund} — ${mgr.cls} (${mgr.ccy}) · Series 1</div></div>
    <div class="meta">Prepared by ${terms.admin}<br><b>Period: ${MONTHS[m - 1]} ${y}</b></div></div>
    <h2>Investor: Meridian Family Office Holdings LLC · ID INV-${mgr.id.toUpperCase()}-0042</h2>
    <table class="kv" style="max-width:420px">
      ${row('Beginning capital balance', f(beg))}
      ${row('Contributions', f(0))}
      ${row('Withdrawals', f(0))}
      ${row('Net profit / (loss) allocated', f(pnl))}
      ${row('Management fee', f(-mgmt))}
      ${row('Incentive fee accrued', f(-incAcc))}
      ${row('Ending capital balance', f(end), true)}
      ${row('Net return for the period', fmtPct(r, mgr.neg))}
      ${row('Ownership of fund NAV', ((beg / (rng.int(300, 900) * 1e6)) * 100).toFixed(2) + '%')}
    </table>
    <div class="disc">This statement is produced by the Fund's administrator from the official books and records of the Fund. Figures are net of fees and accruals and subject to year-end audit. Incentive fees accrue monthly and crystallize annually subject to the high-water mark. Synthetic sample data for software demonstration purposes.</div>
  </body></html>`;
}

// ── estimate email (.eml) ─────────────────────────────────────────────────────
function emlFor(mgr, y, m) {
  const est = estimateFor(mgr, y, m);
  const s = displayedSeries(mgr, y, m);
  const ytd = ytdFor(s, y, y, m);
  const dom = mgr.firm.toLowerCase().replace(/[^a-z]+/g, '').slice(0, 12);
  const subj = `${mgr.fund} — ${MONTHS[m - 1]} ${y} Performance Estimate`;
  const text = `Estimated ${MONTHS[m - 1]} ${y} net performance for ${mgr.fund} (${mgr.cls}, ${mgr.ccy}):\r\n\r\nMTD: ${fmtPct(est, 'minus')}\r\nYTD: ${fmtPct(ytd, 'minus')}\r\n\r\nEstimates are unaudited and subject to revision upon final administrator NAV.\r\n\r\nInvestor Relations\r\n${mgr.firm}`;
  const html = `<html><body><p>Estimated <b>${MONTHS[m - 1]} ${y}</b> net performance for <b>${mgr.fund}</b> (${mgr.cls}, ${mgr.ccy}):</p><table border="0" cellpadding="4"><tr><td>MTD</td><td><b>${fmtPct(est, 'minus')}</b></td></tr><tr><td>YTD</td><td><b>${fmtPct(ytd, 'minus')}</b></td></tr></table><p style="color:#888;font-size:11px">Estimates are unaudited and subject to revision upon final administrator NAV.</p><p>Investor Relations<br>${mgr.firm}</p></body></html>`;
  return `From: Investor Relations <ir@${dom}.example>\r\nTo: operations@allocator.example\r\nSubject: ${subj}\r\nDate: ${new Date(Date.UTC(y, m - 1, 28, 16, 5)).toUTCString()}\r\nMessage-ID: <est-${mgr.id}-${ym(y, m)}@${dom}.example>\r\nMIME-Version: 1.0\r\nContent-Type: multipart/alternative; boundary="b1"\r\n\r\n--b1\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n${text}\r\n--b1\r\nContent-Type: text/html; charset=utf-8\r\n\r\n${html}\r\n--b1--\r\n`;
}

// ── main ──────────────────────────────────────────────────────────────────────
const SERIES = new Map(MANAGERS.map((mgr) => [mgr.id, buildSeries(mgr)]));
const AS_OF = [[2025, 9], [2025, 10], [2025, 11], [2025, 12], [2026, 1], [2026, 2], [2026, 3], [2026, 4], [2026, 5]];

const manifest = { generated_at_note: 'seeded & reproducible', managers: [], documents: [] };
const browser = await chromium.launch();
const page = await browser.newPage();
let count = 0;

for (const mgr of MANAGERS) {
  const rng = makeRng(`${mgr.id}:terms`);
  const terms = {
    mgmt: rng.pick([1.5, 1.75, 2.0]), inc: rng.pick([15, 20, 20, 25]),
    incLabel: rng.pick(['Incentive Fee', 'Performance Fee', 'Performance Allocation']),
    hurdle: rng.pick([null, null, 'SOFR', '5% hard hurdle']),
    redFreq: rng.pick(['Quarterly', 'Quarterly', 'Monthly']),
    notice: rng.pick([30, 45, 60, 90]), lockup: rng.pick([0, 12, 12, 24, 36]), lockHard: rng.uniform() < 0.5,
    gate: rng.pick([10, 20, 25]), admin: rng.pick(ADMINS), auditor: rng.pick(AUDITORS), pb: rng.pick(PBS),
  };
  const aum = { fund: rng.int(150, 2400), firm: 0 };
  aum.firm = aum.fund + rng.int(300, 4000);
  const quirks = [mgr.smooth && 'smoothed_returns_red_flag', mgr.missing && `missing_month_${ym(...mgr.missing)}`, mgr.tpl === 'transposed' && 'transposed_grid', mgr.table === 'borderless' && 'borderless_table', mgr.neg === 'paren' && 'parenthetical_negatives', mgr.inc[0] <= 2016 && 'long_track_record', mgr.ccy === 'EUR' && 'eur_share_class'].filter(Boolean);
  manifest.managers.push({ ...mgr, terms, aum_musd: aum, quirks, final_series: Object.fromEntries(SERIES.get(mgr.id)) });

  for (const [y, m] of AS_OF) {
    const file = `${mgr.id}_${mgr.fund.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/(^-|-$)/g, '')}_${ym(y, m)}.pdf`;
    await page.setContent(factsheetHtml(mgr, y, m, terms, aum), { waitUntil: 'load' });
    await page.pdf({ path: path.join(PDF_DIR, file), format: 'A4', printBackground: true, preferCSSPageSize: true });
    const s = displayedSeries(mgr, y, m);
    manifest.documents.push({
      file, type: 'factsheet', managerId: mgr.id, fund: mgr.fund, share_class: mgr.cls, currency: mgr.ccy,
      as_of: ym(y, m), estimate_cell: { ym: ym(y, m), displayed: s.get(ym(y, m)) },
      displayed_cells: Object.fromEntries(s),
      ytd_by_year: Object.fromEntries([...new Set([...s.keys()].map((k) => +k.slice(0, 4)))].map((yy) => [yy, ytdFor(s, yy, y, m)])),
    });
    count++;
  }
  // one capital-account statement per manager (May 2026)
  const sf = `${mgr.id}_capital-account-statement_2026-05.pdf`;
  await page.setContent(statementHtml(mgr, terms, 2026, 5), { waitUntil: 'load' });
  await page.pdf({ path: path.join(PDF_DIR, sf), format: 'A4', printBackground: true, preferCSSPageSize: true });
  manifest.documents.push({ file: sf, type: 'statement', managerId: mgr.id, fund: mgr.fund, period: '2026-05' });
  count++;

  fs.writeFileSync(path.join(EXTRA_DIR, `${mgr.id}_estimate_2026-05.eml`), emlFor(mgr, 2026, 5));
  // CSV extra for 3 managers (returns export style)
  if (['m01', 'm05', 'm09'].includes(mgr.id)) {
    const rows = [['fund', 'share_class', 'currency', 'month', 'net_return_pct']];
    for (const [k, r] of SERIES.get(mgr.id)) if (r != null) rows.push([mgr.fund, mgr.cls, mgr.ccy, k, (r * 100).toFixed(2)]);
    fs.writeFileSync(path.join(EXTRA_DIR, `${mgr.id}_returns_export.csv`), rows.map((r) => r.join(',')).join('\n'));
  }
}

await browser.close();
fs.writeFileSync(path.join(OUT, 'manifest.json'), JSON.stringify(manifest, null, 2));
console.log(`Generated ${count} PDFs → ${PDF_DIR}`);
console.log(`Extras (eml/csv) → ${EXTRA_DIR}`);
console.log(`Ground truth → ${path.join(OUT, 'manifest.json')}`);
