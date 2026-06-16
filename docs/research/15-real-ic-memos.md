# Real IC Memos — Structure, Verbatim Language, Generation Technique (June 2026)

> **Why this matters (Option B, memo generation):** we found an actual public-pension manager-recommendation packet — SFERS recommending $200M to Impactive Capital (Feb 2022), including the attached NEPC consultant memo — fully extracted. Its structure, phrasing, and disclaimer blocks calibrate the generation prompt so output rings true to people who read these for a living.

## Key Takeaways

- **The real-world pattern is Staff Memo + Consultant Memo in one packet.** SFERS staff memo (13 sections) + NEPC "Investment Memo" with its own structure including a **"Differentiating Factors"** section paired with **"Areas to Monitor / Outstanding Questions"** — balanced framing worth copying.
- **The recommendation sentence is templated and repeated verbatim** (cover, exec summary, body, closing): *"Staff and NEPC recommend an investment of up to $200 million in [Fund], an [strategy] focused on [universe] managed by [Firm]..."* plus a formal motion: *"Move that the Retirement Board... approve to commit up to $X in the [Fund]."*
- **Performance presentation cluster** (all net-of-fees, footnoted with share class): annualized since-inception vs named benchmark + excess; growth-of-$100; alpha; Sharpe; annualized stdev; up/down capture; per-year vs benchmark. E.g. *"24.3% annualized since inception (March 2019) versus 11.4% for R2000 representing excess returns of +12.9%"*; *"$100 invested... would be worth $185.36 (net of fees) today versus $147.73 for the Russell 2000."*
- **Risk framing is "Risks and Mitigating Factors"** — each risk paired with a mitigant — not a bare list.
- **Terms get a Key Terms table up front** (strategy, benchmark, capacity, lockup, redemption + notice, management fee, performance fee/allocation, high-water mark, key persons) + a dedicated Fees & Liquidity section with the share-class recommendation: *"Staff recommends Share Class E with 3-year lock-up, 25% performance fee over Russell 2000, and a high watermark... expects to negotiate a slight discount to the management fee."*
- **For a 1-2 page memo, clone the Executive Summary block**: Description / Performance (3-4 bullets) / Key Investment Rationale / Key Risks — it IS the deliverable at that length.
- **Generation technique: outline-first, section-by-section, shared fact table per call.** WritingPath (NAACL 2025): consistency-focused plan → expand-per-section beats direct generation on quality (LLM + professional-writer eval). Anthropic's own anti-hallucination guidance names the verification moves we designed: quote/fact grounding, **verify-each-claim-or-retract**, external-knowledge restriction; their Citations feature measured a customer's source hallucinations going **10%→0%**. Section-by-section + the same injected fact table per section beats one-shot for numeric consistency.
- **Quality rubric (allocator view):** concrete, evidence-backed, explicit about uncertainties; **facts visibly separated from assumptions**; consistent sections across memos ("avoid decision drift"); short explicit recommendation stating decision + economics + remaining conditions. Maps directly onto our verified/sourced/opinion claim badges.

## The skeleton (compressed from SFERS's 13 sections, for 1-2 pages)

1. Header block — To / Through / From / Date / Subject ("Recommendation to invest up to $X in [Fund]")
2. Recommendation (1-3 sentences, templated) + conditions
3. Executive Summary — Description · Performance bullets · Key Rationale · Key Risks
4. Key Terms table
5. Strategy & role in portfolio (vs the mandate)
6. Performance vs benchmark (net-of-fees, n_months, common window noted)
7. Risks and Mitigating Factors (each with trip-wire)
8. Fees & Liquidity (effective liquidity vs mandate)
9. Recommendation restated + exit criteria

## Phrasing patterns (calibrate the generation prompt)

1. "Staff recommends an investment of up to $X in the {Fund}, a {strategy} focused on {universe} managed by {Firm} ('{Short}')."
2. "{Fund} has generated {N}% annualized since inception ({date}) versus {M}% for {benchmark}, representing excess returns of +{X}%."
3. "$1,000 invested at inception would be worth ${V} (net of fees) versus ${W} for the {benchmark}."
4. "...outperformed its benchmark with an annualized alpha of {a}, with risk management evidenced by a Sharpe ratio of {s}."
5. "{Risk} — mitigated by {mitigant}; monitoring trip-wire: {leading indicator}."
6. "Staff recommends Share Class {X} with {N}-year lock-up, {p}% performance fee, and a high-water mark."
7. "Areas to Monitor: the track record is short and has yet to prove itself through a full business cycle."

## Disclaimer block (reusable, from NEPC's real disclosures)

- "Past performance is no guarantee of future results."
- "The opinions presented herein represent the good faith views of [firm] as of the date of this report and are subject to change at any time."
- "Information used to prepare this report was obtained directly from the investment manager... we cannot guarantee the accuracy of all source information contained within."
- Net-of-fees footnotes state exactly which share class and which index is gross vs net (e.g., peer universes gross vs fund net — disclose the mismatch).
- NEPC's 10-point "characteristics of non-traditional investment strategies" list (volatility/total loss, leverage, illiquidity/lockups, revaluation, no secondary market, lighter regulation, pricing opacity, complex tax, **high fees**, style drift) — the canonical hedge-fund caveat block.

## Sources

- [SFERS — Impactive Capital recommendation packet, Feb 9 2022 (46-page PDF)](https://cdn.mysfers.org/uploads/2022/02/020922-10-Impactive-Capital-Memo-Packet-Final-v2.pdf) — **primary, fully extracted**: staff memo structure, Key Terms table, performance presentation, risks/mitigants, fee/share-class language, NEPC consultant memo + disclaimers.
- [SFERS Investment Committee agendas index](https://mysfers.org/about-sfers/retirement-board-3/agendas-minutes/investment-committee/) — more packets by year.
- [SFERS — Absolute Return asset class review (Sept 2024)](https://cdn.mysfers.org/uploads/2024/09/091124-10-Absolute-Return-Asset-Class-Review.pdf) — hedge-fund-portfolio reporting language.
- [CalPERS — Investment Committee item 5c (Sept 2025)](https://www.calpers.ca.gov/documents/202509-invest-agenda-item05c-00-a/download?inline=) — recommendation prose, considered-alternatives framing, "all return estimates are net of fees."
- [WritingPath (NAACL 2025 Industry)](https://aclanthology.org/2025.naacl-industry.20.pdf) — outline-first → section expansion beats direct generation (LLM + professional-writer eval).
- [Anthropic — Reduce hallucinations](https://platform.claude.com/docs/en/docs/test-and-evaluate/strengthen-guardrails/reduce-hallucinations) — quote grounding, verify-claim-or-retract, external-knowledge restriction, best-of-N.
- [Anthropic — Introducing Citations](https://claude.com/blog/introducing-citations-api) — customer-measured 10%→0% source hallucinations, +20% references.
- [Altss — IC memo glossary](https://altss.com/glossary/investment-committee-memo) — quality criteria: evidence-backed, facts-vs-assumptions, consistency across memos.
- Caveat: a widely-shared long-form-LLM stats post ([brics-econ](https://brics-econ.org/long-form-generation-with-large-language-models-how-to-keep-structure-coherence-and-facts-accurate)) cites "Stanford/MIT 2025" figures with no citations — directionally consistent (outline-first, per-section), but don't quote its numbers.
