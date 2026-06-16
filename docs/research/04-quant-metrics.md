# Fund Performance Metrics — Formulas & Conventions (June 2026)

> **Why this matters:** Option B computes "allocator-grade" metrics that professional investors will scrutinize. Convention errors (wrong annualization, wrong risk-free handling) are the single biggest credibility risk here. This doc pins the exact formulas, the conventions used by reference libraries (verified directly in empyrical-reloaded's source), and the errors to avoid. All metrics assume MONTHLY return series.

## Key Takeaways

- **Use geometric everywhere returns compound**: cumulative return = ∏(1+r_t)−1; annualized return (CAGR) = (∏(1+r_t))^(12/n)−1. Never present arithmetic-mean×12 as "annualized return" — verified as the convention in empyrical-reloaded's source.
- **Sharpe convention**: compute monthly excess returns (r_t − rf_t, both monthly), then annualize the ratio with √12: `Sharpe = mean(excess)/stdev(excess, ddof=1) × √12`. The two classic errors are subtracting an *annual* rf from *monthly* returns, and mixing geometric annualization in the numerator with √12 in the denominator.
- **Sample stdev (ddof=1) is the library convention** — verified in empyrical-reloaded; use it consistently or your numbers won't match any oracle.
- **Downside deviation divides by ALL n observations** (above-target deviations clipped to zero), not just the count of below-target months — verified in empyrical-reloaded. The MAR must be expressed in monthly terms.
- **Max drawdown comes from a compounded wealth index** (running peak, min of V_t/peak − 1), presented with depth, peak/trough dates, and recovery date; Calmar = CAGR / |MaxDD| (original definition uses trailing 36 months; libraries compute full-period — disclose which you use).
- **Risk-free rate**: 3-month T-bill; for monthly fund data use FRED **TB3MS** (monthly frequency, history to 1934) or DGS3MO aggregated monthly. Convert annualized % to monthly: `rf_m = (1 + y/100)^(1/12) − 1`.
- **Test oracle**: use **empyrical-reloaded** (v0.5.12, Jun 2025; pure metric functions, conventions verified in source) and cross-check with **quantstats** (v0.0.81, Jan 2026) — but pass monthly periodicity explicitly; quantstats defaults assume daily/252 data (unverified).
- **Compare funds on the common overlapping window** for correlation/beta/IR (inner-join month-ends, disclose n); never zero-fill missing months; HFRI benchmarks are licensed (non-commercial only) — use S&P 500 TR / AGG-style free proxies and say so.

## Findings

### 1. Return metrics

- **Cumulative return (geometric linking)**: `CumRet = ∏_{t=1..n} (1 + r_t) − 1`. Empyrical-reloaded builds a wealth index exactly this way (verified in source).
- **Annualized return (CAGR convention)**: `AnnRet = (∏(1+r_t))^(12/n) − 1` for n monthly observations. Empyrical implements it as `ending_value ** (1/num_years) − 1` with `num_years = n/12` — algebraically identical (verified in source).
- **Arithmetic vs geometric pitfalls**: arithmetic mean × 12 overstates the compound growth rate; the gap is roughly σ²/2 per year ("variance drag") (unverified). Geometric monthly mean = (∏(1+r_t))^(1/n) − 1.
- **Short records**: do not annualize track records shorter than 12 months — GIPS prohibits annualizing partial-year returns; present cumulative return instead (unverified).

### 2. Risk metrics

- **Annualized volatility**: `σ_ann = stdev(r_monthly, ddof=1) × √12`, using **sample** stdev (divide by n−1). Verified: empyrical-reloaded uses `nanstd(returns, ddof=1)` × `√ann_factor` with `MONTHLY = 12`. The √12 scaling assumes IID returns; hedge-fund return smoothing (positive autocorrelation) makes √12 understate true annual vol — worth a memo footnote (unverified; the Lo 2002 "Statistics of Sharpe Ratios" critique).
- **Downside deviation (target/MAR convention)**: monthly `DD = sqrt( (1/n) × Σ_t [min(r_t − MAR, 0)]² )`, annualized × √12. Key convention: the divisor is **all n observations**, with above-MAR months contributing zero — verified in empyrical-reloaded (`np.clip(adjusted_returns, -inf, 0)`, squared, mean over all, sqrt, × √12). Some retail sources divide by only the below-target count, which inflates DD and breaks comparability — avoid. MAR must be in the same frequency as the returns; common choices: MAR = 0 (typical for hedge funds) or monthly rf (unverified).
- **Maximum drawdown** from monthly series: build wealth index `V_t = ∏_{s≤t}(1+r_s)`; drawdown `D_t = V_t / max_{s≤t}(V_s) − 1`; `MaxDD = min_t D_t` (a negative number). Verified in empyrical (running maximum method). **Presentation convention**: depth (%), peak month, trough month, recovery month (first month V_t regains prior peak; "ongoing" if not recovered), drawdown and recovery lengths in months. Caveat: monthly data understates intra-month drawdowns (unverified).
- **Calmar ratio**: `Calmar = CAGR / |MaxDD|`. Verified: empyrical returns `annual_return / abs(max_drawdown)`, NaN when there is no drawdown. Convention split: the original Calmar definition uses **trailing 36 months**; most libraries compute full-period. Pick one (full-period matches empyrical/quantstats) and label it.

### 3. Risk-adjusted ratios

- **Sharpe ratio (monthly data)**:
  1. Get monthly risk-free series rf_t (see §5)
  2. excess_t = r_t − rf_t
  3. `Sharpe_ann = mean(excess) / stdev(excess, ddof=1) × √12`
  Verified: empyrical does exactly this. **Common errors**: subtracting annual rf from monthly returns (massively negative Sharpes); using a constant rf when the period spans rate regimes (acceptable simplification if disclosed); annualizing numerator as CAGR but denominator as monthly-σ×√12 (inconsistent — the convention is arithmetic mean×12 over σ×√12, which collapses to ratio×√12); ddof mismatch vs the oracle; √12 scaling bias under autocorrelation (Lo 2002, unverified).
  - Converting an annualized T-bill yield (percent) to monthly: `rf_m = (1 + y/100)^(1/12) − 1` (geometric) or `y/100/12` (simple); both appear in practice and differ by <1bp at current rates — pick geometric and document it (unverified).
- **Sortino ratio**: `Sortino_ann = (mean(r_t − MAR) × 12) / DD_ann` — annualized mean excess over MAR divided by annualized downside deviation. Verified: empyrical computes `nanmean(adj_returns) × ann_factor / annualized_downside_risk`. Note the numerator is arithmetically annualized (×12), consistent with the Sharpe treatment.
- **Information ratio / tracking error** vs benchmark: active return a_t = r_t − b_t on aligned months; `TE_ann = stdev(a_t, ddof=1) × √12`; `IR = mean(a_t)/stdev(a_t, ddof=1) × √12` (unverified for specific library defaults; verify quantstats' periods parameter before trusting its output).

### 4. Benchmark-relative analytics

- **Date alignment first**: inner-join fund and benchmark on month-end dates; compute all pairwise stats on the overlapping window only. Misaligned series silently corrupt covariance math.
- **Beta**: `β = Cov(r_fund, r_bench) / Var(r_bench)` on monthly returns. Verified in empyrical. Strict CAPM uses excess returns on both sides; with monthly data and roughly constant rf the difference is small, but excess returns is the defensible default (unverified).
- **Correlation**: Pearson correlation of the aligned monthly pairs.
- **CAPM-style alpha**: regress monthly excess fund returns on monthly excess benchmark returns; the intercept is monthly alpha. Empyrical's convention (verified): annualize **geometrically**: `alpha_ann = (1 + mean_alpha_monthly)^12 − 1`. Simple-excess "alpha" = fund CAGR − benchmark CAGR over the identical window — fine for a memo but label it "excess return," not alpha.
- **Minimum sample caveats**: institutional practice treats ~36 monthly observations as the floor for quoting beta/correlation/Sharpe with a straight face; below ~12 the estimates are noise and should be suppressed or flagged (unverified). Surface n_months alongside every benchmark-relative stat.

### 5. Conventions & pitfalls

- **Missing months**: never zero-fill (a 0% month is a real economic claim that distorts compounding and depresses vol). Options: treat as data-quality error and surface it; compute per-fund stats on the contiguous available series; for cross-fund/benchmark stats, inner-join on available months and disclose. There is no single published standard; the defensible move is explicit disclosure (unverified).
- **Different track-record lengths**: report each fund's own full-period metrics (with inception date and n months shown), but run *comparative* analytics — correlation matrix, beta/alpha, IR, rankings — on the **common overlapping period**, clearly labeled. Comparing CAGRs over different windows is a classic allocator red flag (unverified).
- **Survivorship & backfill bias**: hedge-fund databases drop dead funds and add new funds with pre-listing history, both inflating peer returns — commonly estimated at 1–4%/yr combined (unverified). A CSV "fund universe" is presumptively survivorship-biased; the memo should *say so* rather than correct for it.
- **Net vs gross of fees**: hedge-fund returns are conventionally reported **net**; HFRI indices are net-of-fees; market benchmarks bear no fees — note the asymmetry when quoting "alpha" (unverified). If the CSV includes fee terms, state whether returns are assumed net.
- **Risk-free rate series (FRED)** — all three are 3-month T-bill rates, annualized percent:
  - **TB3MS** — monthly (average of business days), history from 1934. Natural match for monthly returns.
  - **DTB3** — same rate, daily, discount basis.
  - **DGS3MO** — daily constant-maturity, investment (bond-equivalent) basis, from 1982; technically the better measure of earnable return; differs from discount basis by a few bps.
  - Recommendation: TB3MS for monthly fund data (frequency match, longest history). Academic factor datasets (Ken French) use the 1-month T-bill — fine to mention, not required (unverified).

### 6. Reference libraries (status as of June 2026)

- **quantstats** (ranaroussi) — v0.0.81 released Jan 13, 2026; actively maintained; Python ≥3.10. Full metric suite plus HTML tearsheets. Docs "coming soon," so conventions must be read from source. Community fork **quantstats-reloaded** exists on PyPI.
- **empyrical** (quantopian) — dead since 2020. **empyrical-reloaded** (stefan-jansen) — v0.5.12 released Jun 1, 2025; Python 3.10+. Pure computation functions, no plotting.
- **ffn** (pmorissette) — v1.1.5 released Mar 24, 2026; active. `calc_stats` convenience layer; verify rf default and annualization in source before relying on it (unverified).
- **PyPortfolioOpt** — v1.6.0 (Feb 2026); an *optimization* library; wrong tool as a metrics oracle.
- **Recommendation**: use **empyrical-reloaded as the correctness oracle in tests** — small, function-per-metric, conventions exactly as documented above (verified directly in `src/empyrical/stats.py`: MONTHLY=12, ddof=1, CAGR, all-N downside risk, geometric alpha annualization). Cross-check 2–3 metrics against quantstats with explicit monthly periodicity. Known convention differences to watch between libraries: Calmar window (full vs 36m), Sortino numerator annualization, rf handling defaults, ddof — these cause small diffs that look like bugs in review if untested.

### 7. Typical hedge-fund benchmark choices

- **Strategy → benchmark mapping** (allocator convention, unverified except HFRI status):
  - Equity long/short: **S&P 500 TR** (and/or MSCI World); peer index HFRI Equity Hedge.
  - Multi-strategy / FoF: **HFRI Fund Weighted Composite** (verified as "the hedge fund industry's leading benchmark" per HFR); free proxy: 60/40 S&P 500 TR / AGG blend, or T-bills + spread.
  - Credit: Bloomberg US Aggregate (proxy: AGG ETF total return) and/or ICE BofA US High Yield (proxy: HYG).
  - Global macro / CTA: HFRI Macro, SG Trend/CTA indices; cash + absolute-return hurdle also common.
- **HFRI licensing**: HFR licenses website data for **non-commercial use only**; systematic/commercial consumption requires a paid license — verified via hfr.com. The app must not scrape/ship HFRI series.
- **Free proxies for the app**: ETF total-return monthly series (SPY/^SP500TR, AGG, HYG) via Yahoo or shipped as CSV fixtures; mention in the README that HFRI strategy indices would be used in production under license. Always benchmark against **total-return** versions, not price-only indices (unverified; see 05-market-data-apis.md).

## Sources

- [empyrical-reloaded stats.py source](https://raw.githubusercontent.com/stefan-jansen/empyrical-reloaded/main/src/empyrical/stats.py) — primary verification of exact conventions (MONTHLY=12, ddof=1, CAGR, all-N downside risk, running-peak maxDD, geometric alpha annualization, Calmar).
- [empyrical-reloaded repo](https://github.com/stefan-jansen/empyrical-reloaded) — v0.5.12 (Jun 2025), Python 3.10+.
- [quantstats repo](https://github.com/ranaroussi/quantstats) — v0.0.81 (Jan 2026), actively maintained.
- [ffn repo](https://github.com/pmorissette/ffn) — v1.1.5 (Mar 2026), active.
- [PyPortfolioOpt repo](https://github.com/robertmartin8/PyPortfolioOpt) — v1.6.0 (Feb 2026); optimization-focused.
- [Sortino ratio — Wikipedia](https://en.wikipedia.org/wiki/Sortino_ratio) — formula, below-target integral form, warnings on naive discrete shortcuts.
- [Sharpe ratio — Wikipedia](https://en.wikipedia.org/wiki/Sharpe_ratio) — √12 annualization of the monthly excess-return ratio (via search summary).
- [FRED: TB3MS](https://fred.stlouisfed.org/series/TB3MS) / [DTB3](https://fred.stlouisfed.org/series/DTB3) / [DGS3MO](https://fred.stlouisfed.org/series/DGS3MO) — the three 3-month T-bill series.
- [HFRI Indices — HFR](https://www.hfr.com/family-indices/hfri/) and [HFR Indices FAQ](https://www.hfr.com/hfr-indices/hfr-indices-faq/) — benchmark family; licensing restrictions.
- [Calmar Ratio — QuantifiedStrategies](https://www.quantifiedstrategies.com/calmar-ratio/) — CAGR/maxDD; 36-month original window vs full-history.
- [Sortino Ratio Formula — Financial Edge](https://www.fe.training/free-resources/portfolio-management/sortino-ratio-formula-how-to-calculate-it-in-excel/) — MAR frequency-consistency, ×12/×√12 annualization (via search summary).
- [The Sortino Ratio (CFA Institute, PDF)](https://rpc.cfainstitute.org/sites/default/files/-/media/documents/code/gips/the-sortino-ratio.pdf) — CFA/GIPS-hosted Sortino reference (image PDF; read manually).
- [quantstats-reloaded — PyPI](https://pypi.org/project/quantstats-reloaded/) — community fork.
- [Morningstar glossary: Sharpe Ratio](https://awgmain.morningstar.com/webhelp/glossary_definitions/mutual_fund/mfglossary_Sharpe_Ratio.html) — convention corroboration (via search summary).
