# Screenshots

The six screens of AC, all rendered on real seeded data and sharing one provenance / verification language.
Every figure is click-to-source; every answer and document carries a trace.

## Returns Explorer — the centerpiece

![Returns pivot](../screenshots/returns.png)

The funds × months pivot with YTD, the click-to-source entry point. Notice the stat strip
(13 funds · 95 % auto-verified · best-month · 6 flagged), the gold YTD column, accounting-style negatives in
clay, and the flagged-cell treatment that surfaces unverified numbers rather than hiding them.

![Returns provenance drawer](../screenshots/returns-drawer.png)

The shared **provenance drawer** opened on a single return cell. Notice the value in gold, the VERIFIED card
(quote-found · value-matches-quote · YTD reconciles · self-consistency votes + confidence), the source quote
with the figure highlighted, and **View source document →** into the PDF.

## Funds — the full extracted profile

![Fund profile](../screenshots/fund-profile.png)

One manager's complete profile. Notice the forest header band with identity chips, the KPI strip (Latest YTD,
Cumulative return, Best/Worst month) and the growth-of-$1000 cumulative-performance chart vs the committed
S&P 500 TR line, the monthly-returns heat-grid, and **Key terms where every figure carries a `p.N`
provenance chip** (AUM, hurdle, fees, lock-up) — each click-to-source, plus Share classes and the
Identity & aliases panel with its merge count.

## Documents — ingest and watch the live pipeline

![Documents with preview drawer](../screenshots/documents-drawer.png)

The ingest list with the connection bar (Drive status, "synced just now"), Ready / Processing / Needs-review
summary cards, and the **document-preview drawer**. Notice the type/status chips and the "Extracted from this
document" panel with Reprocess and View-source actions.

## Review — the human-in-the-loop queue

![Review queue](../screenshots/review.png)

Everything the pipeline couldn't fully verify. Notice the trust meter (94 % auto-verified · 22 to review), the
severity-dotted queue grouped by failing check (YTD reconcile failed · quote value mismatch), the "Which value
is correct?" decision panel with the suggested value and the evidence quote, and the **Accept / Correct /
Reject** bar with `A` / `C` / `R` keyboard shortcuts and auto-advance.

## Ask — grounded answers with a trace

![Ask](../screenshots/ask.png)

Natural-language questions → grounded answers. Notice the inline citation chips (`F1` `F2`, gold,
click → provenance) under the answer, the **ⓘ How I got this** affordance, and the "2 claims grounded ·
2 sources" footer — answers are built from verified rows, not free text.

## Observability — Pipeline

![Observability pipeline dashboard](../screenshots/observability.png)

Cost, latency, and quality as a product surface. Notice the KPI strip (documents processed, auto-verified
rate, avg cost/document, p95 extract latency), cost-per-day stacked by model, cost-per-document, the
p95-latency-by-stage bars (extraction dominates — the parallel model calls), and spend-by-model
(gpt-5.4 / -mini / -nano).

## Observability — Evals (model choice as evidence)

![Observability evals model comparison](../screenshots/observability-evals.png)

"I chose the model with my own evals." Notice the model-comparison table scoring gpt-5.4 vs -mini vs -nano on
field accuracy, quote-verified rate, hallucination rate and YTD checks against the hand-labeled golden set,
the **SELECTED** badge on gpt-5.4, and the decision note explaining why the smaller models slip on the
returns grid but stay as classifiers.

## Observability — Ask trace (the ⓘ drawer)

![Ask trace drawer](../screenshots/observability-trace.png)

The **ⓘ trace drawer** (dark forest "system" surface, shared by Ask and Observability) showing how an answer
was produced. Notice the `ask_turn` execution timeline, the exact SQL the agent ran (`run_query · 2 rows`),
the **guardrail badges** (SELECT-only · read-only role · statement_timeout), and the trace-cost footer
(model, turns, tokens, $, latency).
