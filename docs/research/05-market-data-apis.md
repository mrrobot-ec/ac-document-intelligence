# Free Market Data APIs — Benchmarks & Risk-Free Rate (June 2026)

> **Why this matters:** Option B must pull live benchmark data from a public API, and anyone running the app must be able to do so with minimal setup. This research was *empirically verified in June 2026* (live API calls) and found several landmines: Stooq's famous keyless endpoint is dead, FRED removed the Wilshire total-return series in 2024, FRED's SP500 is price-only with a 10-year window, and raw Yahoo endpoints 429 instantly. The recommended setup at the bottom routes around all of them.

## Key Takeaways

- **Recommended setup (verified working June 2026): FRED as the primary, setup-proof source** — free API key (instant after creating a fredaccount.stlouisfed.org login), plain JSON GET requests, no SDK needed. Use `DGS3MO` (or `TB3MS`) for the risk-free rate and `SP500` for the equity benchmark, with `frequency=m&aggregation_method=eop` to get month-end levels server-side; compute monthly returns as `P_t/P_{t-1} − 1`.
- **FRED's gaps**: `SP500` is price-return only with exactly a 10-year trailing window (verified: history starts 2016-06-10 as of 2026-06-10); the Wilshire total-return series (`WILL5000IND` etc.) were **removed from FRED on June 3, 2024** and now 404; the ICE BofA bond total-return series (`BAMLCC0A0CMTRIV`) now returns only a ~3-year trailing window (verified empirically).
- **For total-return benchmarks, Yahoo Finance via a maintained library is still the practical free option**: `yahoo-finance2` (npm, v3.15.2, May 2026) and `yfinance` (PyPI, v1.4.1, May 2026) are both actively maintained; the `chart` module supports `interval: "1mo"` (verified in source). Use `^SP500TR` or SPY/AGG adjusted close as total-return proxies — but treat Yahoo as best-effort: raw unauthenticated hits to the endpoints returned instant 429s in testing; the libraries' cookie/crumb handling is what keeps them working.
- **Stooq's keyless CSV endpoint appears dead or hard-blocked as of June 2026** — every variant tested returned "page does not exist." Do not build on it.
- Free-tier math: Alpha Vantage = 25 req/day (too tight); Twelve Data = 800 req/day, 8/min (workable backup); Tiingo free tier is symbol-capped; FRED ≈ 120 req/min (per third-party wrapper docs).
- **Price vs total return matters**: hedge-fund returns are net total returns; benchmarking against a price-only index understates the benchmark by ~1.2–2%/yr of S&P dividend yield and by nearly the entire return of a bond index. Use TR series or ETF adjusted closes, or disclose the limitation.
- **Robustness pattern**: fetch FRED (risk-free + SP500 price) live with the operator's free key; fetch Yahoo TR series through `yahoo-finance2` with try/catch; **ship a small bundled JSON snapshot of benchmark data as a fallback** so the app still runs if Yahoo 429s at runtime.

## Findings

### 1. FRED API (St. Louis Fed)

**API key**: Free; create a `fredaccount.stlouisfed.org` account, then request API keys — issued immediately. Keys are 32-char lowercase alphanumeric. All requests require one.

**Request format** (verified from official docs):
```
https://api.stlouisfed.org/fred/series/observations?series_id=SP500&api_key=YOUR_KEY&file_type=json
```
- `file_type`: default is **xml**; pass `json` explicitly.
- Response shape: `{ "observations": [ { "date": "YYYY-MM-DD", "value": "1065.9", ... } ], ... }` — values are **strings**, and missing values come through as `"."` (handle both).
- `observation_start` / `observation_end` (YYYY-MM-DD), `sort_order`, `limit` (default 100,000 — no pagination worries).
- `frequency=m` aggregates daily series to monthly; `aggregation_method`: `avg` (default), `sum`, `eop` (end of period). For month-end index levels: `frequency=m&aggregation_method=eop`.
- **Gotcha (verbatim from docs)**: "frequency aggregation is currently only available for file_type equal to xml or json".
- `units=pch` can return percent change directly, but computing returns yourself from `eop` levels is more transparent.

**Rate limit**: 120 requests/minute per key (per third-party wrapper docs; official docs only document the 429 error code).

**Series IDs** (verified live 2026-06-10 unless noted):
- `SP500` — daily close, **price return only**, **10-year trailing window only** (S&P DJI licensing). Fine for "last N years"; label honestly.
- `TB3MS` — 3-Month T-Bill Secondary Market Rate, **monthly**, history from 1934. Values are annualized percent.
- `DTB3` — same instrument, daily. `DGS3MO` — 3-Month Constant Maturity, investment basis, daily, from 1982; cleaner risk-free choice; aggregate with `frequency=m`.
- Monthly rf conversion: `rf_m = (1 + y/100)^(1/12) − 1`.
- `WILL5000IND` / `WILL5000PR` — **GONE**. FRED removed all Wilshire index data June 3, 2024 (verified; URLs error).
- Bond TR: FRED has **no Bloomberg US Aggregate**. Closest: ICE BofA TR families, e.g. `BAMLCC0A0CMTRIV` (US Corporate TR, verified live) — but now returns only ~3 years of trailing data even when requesting earlier start dates (verified). Conclusion: FRED is weak for bond TR benchmarks; use AGG adjusted close from Yahoo instead.
- Keyless bonus (verified): `https://fred.stlouisfed.org/graph/fredgraph.csv?id=SERIES` returns CSV with no key — handy for prototyping, but it's the website, throttles aggressively (504s after a few rapid requests), not a contract. Use the real API.

### 2. Yahoo Finance in 2026

- Still **no official free API**; everything is unofficial endpoints + cookie/"crumb" negotiation. Yahoo's stance (quoted in yfinance docs): data is "intended for personal use only" — fine for a demo, not production.
- **yfinance (Python)**: v1.4.1 (2026-05-28), actively maintained. Long history of breakage-and-fix cycles (2023 crumb requirement, recurring 429 waves). `download()/history()` support `interval="1mo"`; note `auto_adjust=True` is now the default, so close prices are dividend/split-adjusted (TR-proxy) unless you opt out.
- **yahoo-finance2 (npm)**: v3.15.2 (2026-05-30), actively maintained (145 releases). **Server-side only** ("not possible to run this in the browser, due to CORS and cookie issues") — fits Next.js API routes. The `chart()` module is the primary historical-data module (prefer over legacy `historical()`); verified in source: `interval` accepts `"1d" | "1wk" | "1mo" | "3mo"`, with `period1`/`period2` and `adjclose` in results. Node 20/22/24, Bun, Deno supported. Docs on JSR (`jsr.io/@gadicc/yahoo-finance2`).
- **Reliability reality check**: direct curl to `query1/query2.finance.yahoo.com/v8/finance/chart/^SP500TR?interval=1mo` returned `Too Many Requests` immediately, with browser UA, from a residential IP — bare endpoint access without the libraries is effectively dead. The libraries work but can 429 under bursty use; add caching and a fallback.
- **Tickers**: `^SP500TR` (S&P 500 Total Return), `^GSPC` (price), `SPY`/`AGG`/`BND` ETFs (use adjusted close). Standard symbols, but endpoint verification was blocked by 429s — confirm at runtime. ETF adjusted-close history goes back decades (SPY 1993, AGG 2003), far deeper than FRED's SP500.

### 3. Other free options

- **Stooq**: historically the best keyless option (`https://stooq.com/q/d/l/?s=spy.us&i=m`). **As of 2026-06-10 every variant tested returned "The page you requested does not exist"** (both domains, browser UA, URL-encoded symbols, daily/monthly). Historically also had low daily quotas and CAPTCHA on bulk downloads. Not viable.
- **Alpha Vantage**: free tier **25 requests/day** (per 2026 pricing sources) — exhausted by a handful of page loads; adjusted-close endpoints reportedly moved to premium (unverified). Not recommended.
- **Twelve Data**: free Basic plan **800 calls/day, 8/min**, US equities/ETFs — viable backup; requires a key.
- **Tiingo**: free tier exists with good EOD adjusted-close data; limits are hourly/symbol-based (~50 symbols/hour per one source; pricing page is a JS SPA, unverified). Extra signup hoop.
- **Polygon.io / EODHD free tiers**: ~5 calls/min with limited history / demo-grade respectively (unverified). Overkill here.

### 4. Total return vs price return

- Hedge-fund monthly returns are **net total returns** (income + price). Benchmarking against a **price-only** index systematically flatters the fund: the S&P 500's ~1.2–2%/yr dividend yield is missing from `SP500`/`^GSPC`; for a bond aggregate, coupon income *is* most of the return.
- Practical free proxies: (a) true TR indexes — `^SP500TR` on Yahoo; ICE BofA `...TRIV` on FRED (short window); (b) **ETF adjusted close** — SPY for S&P 500, AGG/BND for the US Aggregate. Yahoo's adjusted close back-adjusts for dividends/splits multiplicatively, so month-end adjusted-close ratios ≈ monthly total return.
- Caveats on the ETF proxy: ETF TR = index TR − expense ratio (SPY ~0.09%/yr, AGG ~0.03%/yr) ± tracking error; adjusted-close series restate retroactively at each distribution; reinvestment timing differs marginally from index methodology. All immaterial at this scale — just disclose the proxy in the methodology note.
- Keep the comparison's basis consistent: subtract the same monthly rf from both fund and benchmark when computing Sharpe/excess returns.

### 5. Practical recommendation

For a Next.js/Node app that must run with at most one free key:

1. **Primary (guaranteed): FRED with the user's free key** (env var `FRED_API_KEY`; signup ~2 minutes).
   - Risk-free: `DGS3MO` with `frequency=m&aggregation_method=avg` (or `TB3MS` natively monthly); monthly rf = `(1 + y/100)^(1/12) − 1`.
   - Equity benchmark: `SP500` with `frequency=m&aggregation_method=eop`; monthly return `r_t = level_t/level_{t-1} − 1`. Label it "S&P 500 (price return)" honestly, or add the dividend caveat.
   - One fetch per series, cached (e.g., revalidate daily) — trivially under rate limits.
2. **Total-return upgrade (best-effort): `yahoo-finance2` server-side** — `chart("^SP500TR", { period1, period2, interval: "1mo" })` and `chart("AGG", ...)` using `adjclose`. Wrap in try/catch with a **cached/bundled JSON snapshot committed to the repo as fallback**, so the app demos cleanly if Yahoo 429s on the user's network.
3. **Return computation detail**: use month-end (eop) levels aligned to calendar month, drop the current partial month, align dates with fund return dates before computing alpha/beta/Sharpe. Watch FRED's `"."` missing-value sentinel and string-typed values.
4. **Avoid**: Stooq (dead), Alpha Vantage (25/day), scraping Yahoo endpoints directly.

## Sources

- [FRED API: series/observations](https://fred.stlouisfed.org/docs/api/fred/series_observations.html) — official endpoint docs; frequency/aggregation_method/units parameters.
- [FRED API: API Key](https://fred.stlouisfed.org/docs/api/api_key.html) — key required for all requests; free account signup.
- [FRED API: Errors](https://fred.stlouisfed.org/docs/api/fred/errors.html) — 429 rate-limiting (no numeric limit published).
- [fedfred docs — Advanced Usage](https://nikhilxsunder.github.io/fedfred/installation/advanced_usage.html) / [fredr changelog](https://cran.r-project.org/web/packages/fredr/news/news.html) — third-party corroboration of 120 req/min.
- [FRED series: SP500](https://fred.stlouisfed.org/series/SP500) — verified price-only, 10-year window. [DGS3MO](https://fred.stlouisfed.org/series/DGS3MO), [DTB3](https://fred.stlouisfed.org/series/DTB3) — verified titles/frequencies. [BAMLCC0A0CMTRIV](https://fred.stlouisfed.org/series/BAMLCC0A0CMTRIV) — verified ICE BofA US Corporate TR; ~3-year trailing window.
- [Wilshire 5000 — Wikipedia](https://en.wikipedia.org/wiki/Wilshire_5000) — context for FRED's June 2024 Wilshire removal.
- [yfinance — PyPI](https://pypi.org/project/yfinance/) — v1.4.1 (2026-05-28); "personal use only" disclaimer.
- [yfinance issue #2125](https://github.com/ranaroussi/yfinance/issues/2125) — ongoing Yahoo 429 problems.
- [gadicc/yahoo-finance2 — GitHub](https://github.com/gadicc/yahoo-finance2) — v3.15.2 (2026-05-30); server-side only; chart module.
- [yahoo-finance2 chart module source](https://raw.githubusercontent.com/gadicc/yahoo-finance2/dev/src/modules/chart.ts) — verified `interval: "1mo"` support.
- [Why yfinance Keeps Getting Blocked — Medium](https://medium.com/@trading.dude/why-yfinance-keeps-getting-blocked-and-what-to-use-instead-92d84bb2cc01) — 2026 context on Yahoo scraping fragility.
- [Alpha Vantage Pricing 2026 — PulseSignal](https://getpulsesignal.com/pricing/alphavantage) — 25 req/day free tier.
- [Twelve Data Pricing](https://twelvedata.com/pricing) — 800/day, 8/min free.
- [Tiingo Pricing](https://www.tiingo.com/about/pricing) — free tier exists; JS-rendered page, limits unverified.
- [Stooq pricing data intro — QuantStart](https://www.quantstart.com/articles/an-introduction-to-stooq-pricing-data/) — documents the historical endpoint (dead in June 2026 tests). [Stooq bulk downloads](https://stooq.com/db/) — CAPTCHA-gated.
