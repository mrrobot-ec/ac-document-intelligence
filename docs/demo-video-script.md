# AC — 4-Minute Demo Video Script (click-by-click)

> Focus: **Option A (Document Intelligence)**. Also shows **Option B (Memo Builder)**.
> Format: **VOICEOVER** = what you say · **DO** = exact clicks (labels are verbatim from the UI) · **SEE** = what appears.
> Target: ~4:00. Pacing budget in `[brackets]`.

---

## Before you hit record (prerequisites)

1. **OpenAI models enabled** in your project: `gpt-5.4`, `gpt-5.4-nano`, `text-embedding-3-small` (needed for live doc processing + a live Ask). If they're still blocked, use the **keyless fallback** notes inline (browse the already-seeded Ask thread + skip live upload).
2. **Seed loaded** (both workspaces populated): `docker compose exec api python -m tools.seed_demo`. Confirm `http://localhost:3001/returns` and `/memos` both show data.
3. **Five factsheet PDFs staged** for the upload, e.g. from `sample-data/generated/pdfs/`:
   `m02_meridian-macro-fund-lp_2026-02.pdf`, `m10_ironwood-distressed-credit-fund_2026-04.pdf`, `m04_veridian-event-partners-fund_2025-09.pdf`, `m11_quantel-statistical-arbitrage-fund_2026-03.pdf`, `m10_ironwood-distressed-credit-fund_2026-05.pdf`. (Or have a connected Drive folder.)
4. Browser: full-screen, hide the bookmarks bar, 100% zoom, start on **`http://localhost:3001/returns`** (Document Intelligence workspace).
5. **Editing note:** live extraction of 5 factsheets takes ~30–60s. Let it run while you narrate, then **speed-ramp that wait 3–4×** in the edit so the status chips visibly flip received → processing → ready.

---

## SCENE 0 — Hook  `[0:00–0:15]`

**SEE:** the Returns Explorer, populated (left dark-green nav rail, gold "AC" monogram).

**VOICEOVER:**
> "This is AC — it turns a folder of messy fund documents into structured, *verifiable* data. The point isn't that an LLM reads the PDF. It's that **every number is one click from the exact sentence it came from — and it's checked before you're allowed to trust it.** Let me show you."

---

## SCENE 1 — Documents → live extraction  `[0:15–1:15]`  ★ the wow

**DO:** Click **Documents** in the left rail.
**SEE:** the connection bar, four KPI cards (**Ready / Processing / Needs review / Total**), a table of documents.

**VOICEOVER:**
> "AC watches a Google Drive folder — or you can drop files in directly. Let's ingest five fund factsheets right now."

**DO:** Click **↑ Upload** (top-right) → select the 5 staged PDFs → confirm.
**SEE:** five new rows appear at **Received**, then flip to **Processing** (pulsing gold) and on to **Ready** — live, no refresh (it's streaming over SSE).

**VOICEOVER (while they process):**
> "Each document runs a pipeline: classify it, extract the returns grid, vote three times for self-consistency, then verify every cell — the quote has to contain the figure, year-to-date has to reconcile to the monthly compounding. Watch the statuses update live."

**DO:** Point the cursor at any row that lands on **Needs review** (clay).
**VOICEOVER:**
> "This one didn't pass verification, so AC refuses to trust it and routes it to a human queue — instead of silently guessing. We'll come back to it."

> **Keyless fallback:** if models are off, skip the upload — the table already shows 11 seeded `Ready` docs; say "these were ingested earlier" and move on.

---

## SCENE 2 — Returns → click-to-source provenance  `[1:15–1:55]`  ★ the differentiator

**DO:** Click **Returns** in the rail.
**SEE:** a pivot of funds × months with a bold gold **YTD** column; a KPI strip (**Funds / Auto-verified / Best month / Flagged**); **Year** (2025) and **Strategy** filters; **Export CSV ↓**.

**VOICEOVER:**
> "Here's the extracted data — every fund, every month. The headline says 95% auto-verified. Now the important part."

**DO:** Click any **month return cell** (pick a normal, non-flagged one).
**SEE:** the right **Provenance** drawer opens — the value, a green **✓ Verified** card ("Quote found on page N", "Value matches quote", "YTD reconciles", "N/3 votes agree"), and a **Source quote** with the exact figure highlighted in a gold mark, plus **View source document →**.

**VOICEOVER:**
> "One click. There's the number, the checks it passed, and the literal sentence from the PDF with the figure highlighted. An allocator can trust this because they can *see where it came from and how it was checked.*"

---

## SCENE 3 — Review → fail-closed queue  `[1:55–2:30]`

**DO:** Click **Review** in the rail (the item shows a clay badge — **22**).
**SEE:** a **Trust meter** ("94% auto-verified / 22 to review") and filter chips (**Quote value mismatch**, **Ytd reconcile failed**, **Possible duplicate fund**).

**VOICEOVER:**
> "Everything that failed verification lands here — never in your data silently."

**DO:** Click the first item under **Quote value mismatch**.
**SEE:** the decision panel — **"Which value is correct?"**, a why-flagged box, **Suggested** vs **In source** value cards, and the **Evidence** quote with the flagged figure highlighted in gold.

**VOICEOVER:**
> "AC shows the conflict side by side with the source. I confirm the right value—"

**DO:** Click **Accept …** (the green button; keyboard **A** also works).
**SEE:** the item resolves, the list auto-advances, the badge ticks down, and the trust meter rises.
**VOICEOVER:**
> "—and that correction flows straight back into the Returns data, live."

---

## SCENE 4 — Ask → grounded answer + trace  `[2:30–3:05]`  ★ the agent + observability

**DO:** Click **Ask** in the rail → in the composer type (verified-clean, and it bridges from Review):
> `Show flagged returns for the macro funds`
>
> *(Backups, both verified clean: `What are Brightwater's fees?` · `Compare YTD across strategies`. **Avoid** anything with "S&P 500" or "this year" — there's no benchmark in this schema and current-year rows don't exist yet, so the agent will correctly refuse.)*

**DO:** Press **Enter** (or the round green **↑**).
**SEE:** an answer that resolved "the macro funds" to **Aurelius Global Macro** and lists its flagged monthly returns, with inline **F1 / F2** citation chips.

**VOICEOVER:**
> "Ask is a SQL agent over the *verified* data — not a vector-search chatbot. Notice it resolved the nickname 'macro funds' to the right entity, and it surfaces exactly the returns we just saw flagged. And it's fully auditable—"

**DO:** Click **ⓘ How I got this** under the answer.
**SEE:** the dark **trace drawer** — the span tree, the **SQL** it ran with green guardrail badges (**✓ SELECT-only · ✓ read-only role · ✓ statement_timeout**), and each LLM call with its **cost**.

**VOICEOVER:**
> "Every answer shows the exact SQL, the safety guardrails it passed, and what it cost. Nothing is hidden."

> **Optional [+5s]:** click **Observability → Evals** to flash the model-comparison table ("I picked the model with my own evals — gpt-5.4 at 11/12 on the golden set").
> **Keyless fallback:** if models are off, open the seeded question in the left history rail instead of typing a new one — the saved answer + trace render without a key.

---

## SCENE 5 — Option B: Memo Builder  `[3:05–3:50]`

**DO:** Click the **workspace switcher** (the **▾** caret next to the AC monogram, top-left) → choose **Memo Builder**.
**SEE:** the nav changes to **Universe / Dashboard / Mandate / Memos**; you land on **Universe**.

**VOICEOVER:**
> "The same provenance discipline, applied to portfolio construction. You upload a CSV fund universe — AC maps the columns, validates it, and flags problems."

**DO:** Click the dataset **Global Diversifiers — 2023–2026** (status **ready**).
**SEE:** the auto-applied column mapping, a clean validation report, and the funds table. (Mention the **Frontier Opportunities** dataset above it sits in **blocked** — that's the remediation story.)

**DO:** Click **View dashboard**.
**SEE:** the metrics table (**Sharpe / Vol / Drawdown / CAGR …**) and the **Growth of $1,000 / Drawdown / Monthly returns** charts.
**VOICEOVER:**
> "Sharpe, volatility, drawdown — computed from the returns, golden-tested, with the benchmark overlaid."

**DO:** Click **Mandate** in the rail (the seeded **Low-vol diversifier, quarterly liquidity**).
**SEE:** the **pass / fail matrix** (7 pass, 2 fail) and the ranked **shortlist** with scores. Expand a failing row's **Why ▾**.
**VOICEOVER:**
> "Define a mandate and AC screens the universe — here two funds fail, one on the liquidity gate, one on the volatility cap, each with the reason spelled out."

**DO:** Click **Memos** in the rail → open the IC memo.
**SEE:** the memo prose with inline **claim markers** and the stats chips (**Verified / Sourced / Mismatch**).

**DO:** Click the **mismatch** claim — the one reading **"compounded roughly 44.2% cumulatively."**
**SEE:** the claim drawer — the **Computed fact** (≈ **36.15%**) and the stated token flagged **outside tolerance**.

**VOICEOVER:**
> "This is the moat: every number in the memo is bound to a computed fact. Here the draft overstated a return — and the audit caught its own number. Nothing ships unverified."

**DO:** Click **Export Markdown**.
**VOICEOVER:** "And the whole memo exports with its citations intact."

---

## SCENE 6 — Close  `[3:50–4:00]`

**SEE:** cut back to the Returns provenance drawer (or hold on the memo claim drawer).

**VOICEOVER:**
> "Extraction-first, per-field provenance, fail-closed verification, and a claim-by-claim audit trail. Every number — one click from its source, and checked before you trust it. That's AC."

---

### Quick path cheat-sheet (no narration)
`/returns` → Documents → **Upload** 5 PDFs (watch chips) → Returns → click a cell (provenance) → Review → click item → **Accept** → Ask → type "Show flagged returns for the macro funds" → **ⓘ How I got this** → workspace switcher → **Memo Builder** → Universe → *Global Diversifiers* → **View dashboard** → Mandate → **Why ▾** → Memos → open memo → click the **mismatch** claim → **Export Markdown**.
