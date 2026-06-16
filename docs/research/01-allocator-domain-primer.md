# Allocator Domain Primer

> **Why this matters:** An allocator selects external hedge fund managers for family offices/advisors. Both build options simulate those internal workflows. This primer is the fastest path to (a) sounding native in the README, (b) generating *realistic* synthetic fund documents and data, and (c) building screens/memos that match how allocators actually think. Researched June 2026; claims marked "(unverified)" come from background knowledge rather than fetched sources.

## Key Takeaways

- **The allocator's core mental model is a two-track evaluation**: Investment Due Diligence (IDD — "can this manager generate the returns?") vs. Operational Due Diligence (ODD — "will investors actually receive them?"). At institutional allocators ODD typically holds veto power. Everything you build (extraction, screening, memo) feeds one of these two tracks.
- **The factsheet is the canonical extraction target**: a 1–2 page PDF with a fund/share-class header, a monthly-returns grid (rows = years, columns = Jan–Dec + YTD), AUM, a key-terms block (fees, liquidity), risk stats, service providers, and heavy disclaimers. There is **no standard layout** — terminology and structure vary widely across managers, so extraction logic must handle synonyms ("incentive fee" = "performance fee" = "performance allocation") and varying table shapes.
- **Returns are share-class-specific and net-of-fees**: one fund has many share classes (currency, fee level, founders class) and, under series accounting, many series. Synthetic data must specify which class/series a return belongs to, and the latest month is usually flagged "estimate."
- **Fee/liquidity terms cluster in tight, realistic ranges**: management fee 1.5–2%, incentive 20% with high-water mark, redemptions quarterly on 30–90 days' notice, lockups 1–3 years, gates 5–25% (verified via Proskauer). Synthetic documents that violate these ranges will read as fake.
- **Strategy buckets carry expected return/vol/correlation signatures** (e.g., equity market neutral ≈ low-single-digit vol, near-zero beta; CTA ≈ 10–15% vol, near-zero long-run correlation, "crisis alpha"). Mandate screening is largely "does this fund's stats profile match its claimed bucket and the mandate's constraints?"
- **A capital account statement is a simple roll-forward**: beginning balance + contributions − withdrawals + net P&L − management fee − incentive fee = ending balance, plus ownership % and YTD return — the cleanest structured document to synthesize and parse.
- **A defendable IC memo is a decision document, not a research essay**: explicit recommendation + sizing up front, performance vs. benchmark/peers reconciled to administrator data, risks each paired with probability/severity/mitigant/trip-wire, terms compared to peers, an ODD summary, and explicit exit/redemption triggers.
- **Encode red flags as features**: self-administered fund, non–Big 4 or frequently changed auditor, delayed audits, returns "too smooth" (high serial correlation), liquid redemption terms on illiquid assets, single-investor AUM concentration, style drift vs. stated strategy.

## Findings

### 1. Anatomy of a Hedge Fund Factsheet

A monthly factsheet (also called a **tear sheet**) is the standard marketing/reporting one-pager (often 2 pages). Sections found across institutional-quality factsheets:

**Header / identification block**
- Fund legal name + **share class** (e.g., "Atlas Global Opportunities Fund Ltd — Class A (USD)"; UCITS funds add ISIN; some add Bloomberg ticker) (unverified)
- Management company name and logo; strategy classification (e.g., "Equity Long/Short — Global"); inception date; fund domicile (Cayman Islands, Delaware, Ireland/Luxembourg for UCITS); report "as of" date; contact info
- **AUM, two numbers**: fund/strategy AUM vs. firm-wide AUM (e.g., "Fund AUM: $850M / Firm AUM: $2.3B") (unverified)

**Performance section**
- The classic **monthly returns grid**: rows = calendar years (typically 2–5+ years to inception), columns = Jan…Dec + a "YTD"/"Year" column. Returns are **net of all fees**, in the share class currency, usually to 2 decimals (e.g., "+1.24%", "-0.87%"). Latest month often asterisked "*estimate, subject to final administrator NAV" (estimate flag unverified)
- Annualized return rows: 1Y, 3Y, 5Y, Since Inception ("ITD" / "SI")
- Benchmark column(s): the relevant strategy index (HFRI/HFRX sub-index, SG CTA Index for managed futures) and often S&P 500 or MSCI World
- A **cumulative performance chart** ("Growth of $1,000 since inception") vs. benchmark (unverified)

**Risk statistics block** (typical fields): annualized volatility (standard deviation), Sharpe ratio, Sortino ratio, maximum drawdown, beta and correlation to S&P 500/MSCI World and to the strategy index, % positive months, best/worst month, sometimes skew/kurtosis, up/down capture.

**Exposure / portfolio section** (strategy-dependent, unverified): gross exposure (e.g., 180%), net exposure (e.g., 35%), long/short book sizes, number of positions, top-10 concentration, sector/geography pie charts; macro/CTA funds instead show margin-to-equity, VaR, asset-class risk allocation.

**Key terms block** — the fields the extraction app must capture (typical values verified via Proskauer where noted):
- Management fee: **1.5–2% of NAV annually**, paid monthly/quarterly (Proskauer)
- Incentive/performance fee: **typically 20% of annual net appreciation** (Proskauer); founders classes at e.g. 1%/10% (unverified)
- **Hurdle rate**: incentive only above a threshold (e.g., SOFR or 5%), sometimes with manager catch-up (Proskauer)
- **High-water mark**: no incentive on gains until prior losses recovered; "modified HWM" variant: half-rate incentive (10%) until 200% of losses recovered (Proskauer)
- Subscriptions: monthly. Redemptions: **quarterly on 30–90 days' notice**, proceeds within 30 days (Proskauer); 45/60/90-day notice all common (unverified)
- **Lockup**: 1–3 years, hard (no redemption) or soft (redeemable with 2–5% early-redemption fee) (Proskauer for 1–3yr; soft-lock fee range unverified)
- **Gate**: redemptions capped at 5–25% of fund NAV (fund-level) or of the investor's holding (investor-level) per redemption date (Proskauer)
- Minimum investment: commonly $1M offshore, $5M+ institutional classes (unverified)
- Structure: master-feeder (Cayman master + Cayman offshore feeder + Delaware LP onshore feeder) (unverified)

**Service providers** (unverified — realistic names for synthetic data): Administrator (Citco, SS&C GlobeOp, Northern Trust, MUFG, Apex, NAV Consulting); Auditor (EY, KPMG, PwC, Deloitte — Cayman offices; EisnerAmper/RSM for smaller funds); Prime broker(s) (Goldman Sachs, Morgan Stanley, J.P. Morgan, UBS — multi-PB is standard post-2008); Legal counsel (Maples, Walkers offshore; Seward & Kissel, Schulte Roth onshore); Custodian.

**Commentary + disclaimers**: a short monthly commentary paragraph (performance drivers, positioning, outlook); then dense disclaimers — "for informational purposes only, not an offer to sell," past-performance language, "accredited investors / qualified purchasers only," confidentiality notice (unverified).

**Cross-manager variance** (important for the extraction app; unverified): page layouts range from dense quant tear sheets to glossy 2-pagers; terminology varies ("performance fee"/"incentive allocation"/"carry"; "volatility"/"standard deviation"; "ITD"/"SI"/"Since Inception"); some report both gross and net returns; some report MTD/QTD/YTD/1Y/3Y/5Y/ITD rows instead of (or in addition to) the year×month grid; CTAs show margin-to-equity and sector risk budgets where equity funds show exposures; UCITS factsheets add SRRI/SRI risk indicator and ISINs. ProFundCom's review of real examples emphasizes design/branding variance — confirming there is no enforced template.

### 2. Other Documents Allocators Ingest

**Capital account statement** (monthly, produced by the administrator, per-investor). Typical line items (structure unverified; fee mechanics verified via CFI, AnalystPrep, SS&C):
- Investor name/ID, fund name, share class & series, statement period
- **Beginning capital balance**
- Contributions / subscriptions; Withdrawals / redemptions
- Net investment income (loss); Realized gain (loss); Change in unrealized appreciation (depreciation) — often collapsed to "Net P&L allocated"
- **Management fee** (e.g., 2%/12 of month-start balance); **Incentive fee/allocation** (accrued monthly, **crystallized** at period end at reported NAV — verified via SS&C Technologies); other fund expenses
- **Ending capital balance**; MTD/QTD/YTD net return %; investor's ownership % of the fund
- Unitized funds instead show: NAV per share, shares held, market value
- Wrinkle worth modeling: **series accounting vs. equalization** — funds either issue a new share series each subscription month (each with its own HWM, rolled up into Series 1 after crystallization) or use an equalization credit/deficit per investor (SS&C Technologies)

**Monthly/quarterly investor letters** (unverified): performance recap, attribution (top winners/detractors), current exposures/positioning, market outlook, occasional organizational updates (hires, AUM). Free-form prose; tone ranges from one paragraph to 20 pages.

**Performance estimate emails** (unverified): short emails sent weekly or a few business days after month-end (T+3–T+5), e.g., "The Fund's estimated net return for May 2026 is +1.2% (Class A USD), bringing YTD to +4.8%. Final NAV from the administrator mid-month." Allocators parse these to maintain "flash" estimates ahead of official administrator statements; estimate-vs-final discrepancies are themselves a monitoring signal. **These are perfect HTML-email synthetic documents for Option A.**

**DDQs** — the **AIMA Illustrative DDQ** is the industry standard (verified via aima.org): modular — Investment Manager DDQ with Short Form Manager Module (Overview, Governance, Operations/Risk Management) and Short Form Fund Module for open-end funds; specialized variants for liquid alternatives, private credit, managed accounts. Content spans firm governance, ownership, personnel, investment strategy, risk management, operational infrastructure, valuation, service providers, compliance/regulatory, IT/BCP. Allocators treat the DDQ as an *early* step — answers are self-reported and get independently verified (call the auditor, check regulatory databases, court records).

**Form ADV** (unverified): the SEC registration filing for investment advisers, public on the IAPD website. Part 1A is structured data — regulatory AUM (RAUM), employee counts, ownership, disciplinary history, custody answers; **Schedule D Section 7.B.1** lists each private fund with fund ID, type, gross asset value, number of beneficial owners, minimum investment, and named auditor/administrator/prime broker/custodian. Part 2A ("the Brochure") is narrative: fees, strategies, risks, conflicts. Allocators cross-check ADV data against DDQ and factsheet claims.

### 3. Hedge Fund Strategy Taxonomy

Aurum's published taxonomy (verified, aurum.com) is a realistic master/sub-strategy scheme to copy for synthetic data: **Arbitrage** (convertible bond, volatility, tail protection, opportunistic); **Credit** (credit relative value, distressed, structured credit, direct lending, multi-credit); **Equity Long/Short** (US/Europe/APAC/Global, sector, fundamental equity market neutral); **Event Driven** (merger arbitrage, activist, opportunistic, multi-strategy event); **Long Biased**; **Macro** (global macro, fixed income RV, EM, commodities); **Multi-Strategy**; **Quant** (CTA/trend, stat arb, quant equity market neutral, quant macro/GAA, risk premia); **Crypto**. Note: vendors classify differently and many funds straddle buckets — a realistic data problem to simulate.

Expected profiles allocators carry in their heads (**all figures unverified** — consensus rules of thumb consistent with HFRI-index history; good targets for synthetic return generation):

| Strategy | Net return (ann.) | Vol (ann.) | Equity correlation/beta | Notes |
|---|---|---|---|---|
| Equity long/short | 6–12% | 8–12% | corr 0.7–0.9, beta 0.3–0.6 | Up/down capture asymmetry is the pitch |
| Equity market neutral | 4–8% | 2–6% | ~0 beta, corr <0.3 | Sharpe 1–2 expected; leverage 3–6x |
| Event-driven (merger arb) | 4–8% | 3–6% | low normally, spikes in crises (deal breaks) | Short-vol-like profile |
| Event-driven (broad) | 6–10% | 6–10% | corr 0.6–0.7 | |
| Credit / distressed | 6–12% | 5–10% | corr to high-yield; negative skew | Illiquid; quarterly+ liquidity, gates common |
| Global macro | 5–12% | 5–15% | corr 0–0.3 | Potential positive skew, crisis convexity |
| Managed futures / CTA | 4–10% | 10–15% | ~0 long-run; negative in sustained sell-offs | "Crisis alpha" (2008, 2022); daily/weekly liquidity |
| Relative value / FI arb | 5–9% | 3–6% | low | High Sharpe normally, fat left tail; leverage 5–10x+ |
| Multi-strategy platform | 8–12% | 4–8% | low | Sharpe 1.5–3 for top platforms; toughest liquidity (quarterly with 25% investor gate = ~1yr+ to fully exit) |

Realism guardrails for synthetic monthly returns (unverified): individual months mostly within ±5% for low/mid-vol strategies; max drawdowns ~5–10% (market neutral, merger arb), 10–25% (L/S equity, event, credit), 15–30% (CTA); a 10-year track with Sharpe >2.5 and no down year should be reserved for the "too good to be true" red-flag fixture.

### 4. How Allocators Evaluate Managers

**The IDD/ODD split**: IDD evaluates return generation — strategy clarity, edge, track record quality, risk management, pricing methodology, capacity; ODD evaluates whether investors will actually receive returns — service-provider independence, legal structure, compliance, personnel, trade allocation, cash controls, fraud risk. ODD is run by a separate team and at most institutions carries an independent veto (veto convention unverified).

**Quantitative screens** (unverified — typical mandate-screen parameters for Option B): track record ≥ 3 years (36 monthly data points minimum); fund AUM ≥ $100–250M (some mandates cap % of fund owned — e.g., "our ticket ≤ 10% of fund AUM"); Sharpe ≥ 1.0; max drawdown within strategy norms; annualized vol within mandate band; correlation to the allocator's existing book ≤ 0.5; % positive months; behavior in named stress windows (2008, Aug 2015, Mar 2020, 2022); beware survivorship and backfill bias in databases.

**Qualitative factors** (unverified): team pedigree (spun out of a known platform like Millennium/Citadel/Viking is a classic positive), repeatable and explainable process, an articulable **edge** (informational, analytical, structural, or behavioral), GP co-investment/"skin in the game," capacity discipline (will they close the fund?), team depth and succession, alignment of fee terms.

**Red flags** (composite; mostly standard ODD canon, unverified): refusal to complete a DDQ or vague answers; **self-administered fund** (no independent administrator striking NAV); unknown auditor, auditor changes, qualified opinions, or chronically late audited financials; **style drift** (returns/exposures inconsistent with stated strategy); AUM concentration (largest investor > 25%); returns too smooth — high serial correlation suggests stale or managed marks (the Madoff lesson); manager-marked Level 3 assets without independent valuation; **liquidity mismatch** (monthly redemptions offered on illiquid credit/PE-like assets); heavy use of side pockets after losses; key-person dependence; regulatory/disciplinary history on Form ADV; high investment-team turnover.

### 5. The IC Memo

General IC-memo discipline (verified via tosea.ai guide): 15–25 page body + large appendix; **executive summary answers "what are we approving, on what terms, why now"**; every section title is a claim, not a category ("Returns are explained by sector beta, not stock selection" beats "Performance Analysis"); the risk section gives each risk a probability, a quantified severity, a concrete mitigant, and a **leading-indicator trip wire**; defendability checklist includes all numbers tying to one reconciled dataset, the bear case shown, and conflicts disclosed up front. Committees read the exec summary first, then jump to risks and numbers.

Adapted structure for an **allocator's fund-investment memo** (section list unverified — consistent with institutional consultant practice):
1. **Executive summary & recommendation** — fund, strategy bucket, the ask ("approve $25M initial allocation, ~2.5% of portfolio, Class A, quarterly liquidity"), role in portfolio (return enhancer / diversifier / hedge), 3-bullet thesis
2. **Organization** — firm history, ownership, AUM by product over time, key personnel & turnover
3. **Strategy & edge** — what they do, why the edge persists, capacity estimate, current positioning
4. **Performance analysis** — track record table (net, by share class), vs. strategy benchmark and named peer group; rolling 12/36-month returns; drawdown table (depth, length, recovery); factor/beta decomposition (how much is market beta vs. alpha); performance in stress periods; **data reconciled to administrator statements, not manager marks alone**
5. **Portfolio fit** — correlation matrix vs. existing managers, pro-forma effect on portfolio vol/drawdown, overlap analysis
6. **Risk factors & mitigants** — key-person, leverage, liquidity mismatch, concentration, counterparty — each with mitigant and monitoring trip wire
7. **Terms & liquidity analysis** — full fee load vs. peers, hurdle/HWM/crystallization frequency, lockup/gate/notice mapped against underlying asset liquidity, side-letter asks (fee discount, capacity rights, transparency, MFN)
8. **Operational due diligence summary** — service providers, valuation policy, cash controls, BCP, ODD rating/conditions
9. **Legal, structural & tax** — vehicle and domicile, master-feeder, ERISA/UBTI considerations
10. **Recommendation, sizing & exit criteria** — explicit conditions, ramp plan, and **what would make us redeem** (e.g., key-person departure, drawdown beyond X%, style drift, AUM doubling)
11. **Appendix** — DDQ, reference-call notes, full statistics, ODD report

What makes it "defendable": the memo is a fiduciary record — a future reader (or lawyer) must see that the committee knew the risks, sized accordingly, verified data independently, recorded dissent, and pre-committed to exit triggers. Hindsight-proof beats persuasive.

### 6. Vocabulary Glossary (~24 terms to use correctly)

Terms marked (P) verified via Proskauer; (A) via Aurum/AIMA/SS&C fetches; others unverified background knowledge.

1. **NAV (net asset value)** — fund assets minus liabilities; struck monthly by the administrator; "NAV per share" for unitized funds. **GAV** = gross asset value, before liabilities/leverage netting; GAV/NAV ratio is a leverage indicator.
2. **Management fee** (P) — 1.5–2% of NAV annually, paid monthly/quarterly regardless of performance.
3. **Incentive/performance fee (or allocation)** (P) — typically 20% of net new appreciation; "allocation" is the tax-efficient partnership form. Together: "**2 and 20**."
4. **High-water mark** (P) — no incentive fee until prior losses are recouped; tracked per investor/series.
5. **Hurdle rate** (P) — minimum return before incentive accrues; *soft* hurdle pays on the whole gain once exceeded (often with manager **catch-up**), *hard* hurdle only on the excess.
6. **Crystallization** (A) — the moment accrued incentive fees become permanently payable (usually annually at Dec-31 NAV); quarterly crystallization is worse for investors.
7. **Lockup** (P) — period (1–3 yrs) when redemptions are barred; **hard** (prohibited) vs. **soft** (allowed with a 2–5% early-redemption fee).
8. **Notice period** (P) — advance written notice required to redeem, typically 30–90 days before the redemption date.
9. **Gate** (P) — cap on redemptions per dealing date, 5–25%; **fund-level** (% of fund NAV, pro-rated across redeemers) vs. **investor-level** (% of the investor's own holding).
10. **Side pocket** (P) — illiquid assets segregated into a non-redeemable share class (typically capped at 5–25% of assets); new investors don't participate.
11. **Suspension / redemption in kind** (P) — manager rights to halt redemptions or pay in securities.
12. **Master-feeder** (A/P) — onshore (Delaware LP, for US taxable) and offshore (Cayman Ltd, for non-US/US tax-exempt) feeders investing into one Cayman master fund where all trading happens.
13. **UCITS** (A) — EU-regulated liquid-alternative wrapper with daily/weekly liquidity, leverage and concentration limits.
14. **Pari passu** — on equal footing; e.g., a managed account run pari passu with the flagship fund.
15. **Side letter / MFN** (A) — bilateral agreement granting an investor special terms; **most-favored-nation** clause entitles the investor to any better terms granted to others.
16. **Gross exposure / net exposure** — longs + |shorts| as % of NAV (gross, e.g., 180%) vs. longs − shorts (net, e.g., 35%).
17. **Drawdown / max drawdown** — peak-to-trough decline in NAV; quoted with depth, length, and recovery time.
18. **Sharpe / Sortino ratio** — excess return per unit of volatility / per unit of downside volatility; Sharpe ≥ 1 is the conventional screening bar.
19. **AUM vs. RAUM** — marketing assets under management vs. regulatory AUM reported on Form ADV (gross, can be much larger).
20. **Series accounting / equalization** (A) — the two mechanisms to charge incentive fees fairly to investors entering at different NAVs.
21. **Prime broker / administrator / custodian** — the PB finances and clears trades; the independent administrator strikes NAV and keeps the investor register (its absence = red flag); the custodian holds assets.
22. **Key-man (key-person) clause** (P) — provision triggering redemption rights or wind-down if named principals depart.
23. **Capacity** — the AUM level beyond which a strategy's returns degrade; capacity discipline (closing to new money) is a quality signal.
24. **DDQ / ODD** (A) — due diligence questionnaire (AIMA's is the standard) and operational due diligence, the verification track with veto power.

## Sources

- [AIMA — Due Diligence Questionnaires](https://www.aima.org/sound-practices/due-diligence-questionnaires.html) — the industry-standard DDQ family and its modules.
- [Aurum — Hedge fund strategy definitions](https://www.aurum.com/hedge-fund-strategy-definitions/) — a real allocator's full strategy taxonomy; copy for synthetic fund classification.
- [Proskauer — Hedge Start: Key Hedge Fund Terms](https://www.proskauer.com/pub/proskauer-hedge-start-key-hedge-fund-terms) — law-firm definitions with typical numeric ranges for fees, HWM, lockups, gates, side pockets, redemption terms.
- [Tosea — How to Build an Investment Committee Memo Deck (2026)](https://tosea.ai/blog/investment-committee-memo-deck-complete-guide-2026) — IC memo section spine, risk-slide structure, defendability checklist.
- [ProFundCom — Monthly Factsheet Examples and Template for Hedge Funds](https://profundcom.net/monthly-factsheet-examples-and-template-for-hedge-funds/) — real factsheet examples; confirms layout variance across managers.
- [Collateral Partners — Hedge Fund Investor Relations Materials](https://collateral.com/blog/hedge-fund-investor-relations-materials) — factsheet section list (via search summary).
- [SS&C — Understanding Performance Fees: Series vs Equalization](https://www.ssctech.com/blog/understanding-performance-fees-in-hedge-funds-series-vs-equalization) — crystallization and series/equalization accounting.
- [CFI — 2 and 20 Hedge Fund Fee Structure](https://corporatefinanceinstitute.com/resources/career-map/sell-side/capital-markets/2-and-20-hedge-fund-fees/) — baseline fee economics.
- [Inventive — AIMA DDQ Template guide](https://www.inventive.ai/blog-posts/aima-ddq-template) — DDQ topic coverage and IDD-vs-ODD framing.
- [Ryan O'Connell, CFA — Hedge Fund Due Diligence](https://ryanoconnellfinance.com/hedge-fund-due-diligence/) — manager-evaluation process, independent verification practices.
- [AnalystPrep — Categorization of Hedge Fund Strategies (CFA L2)](https://analystprep.com/study-notes/cfa-level-2/an-overview-and-categorization-of-hedge-fund-strategies/) — CFA-curriculum strategy buckets.
- [AIMA — Glossary of common terms](https://www.aima.org/article/glossary.html) — authoritative industry glossary for additional terms.
- [Simmons & Simmons — Essential Guide to Hedge Fund Side Letters](https://www.simmons-simmons.com/en/publications/cm7bvb21q00eit1g4mxd1bfwc/essential-guide-to-hedge-fund-side-letters) — side letters and MFN context.
- [Addepar/Stanford — Investment Memos and Decision-Making](https://longterminvesting.stanford.edu/sites/g/files/sbiybj23856/files/media/file/addepar-investment-memos-and-decision-making.pdf) — allocator-memo research at Stanford's Long-Term Investing initiative (fetch blocked; exists as reference).
