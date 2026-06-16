# Agent Memory — Research-Backed Design

> How to add **memory** to the Ask agent in a way that is *auditable and uniquely defensible for an allocator*. Synthesized from 5 parallel literature surveys (2023–2026). The thesis: don't bolt on a generic memory layer — extend our **PROVENANCE + FAIL-CLOSED VERIFICATION** discipline to what the agent learns. The result is **auditable, bi-temporal, self-improving memory** — which the 2026 literature shows is exactly where the field is heading *and* what finance compliance requires.

## 0. The one-paragraph pitch

Generic chat memory (Mem0, MemGPT, LangMem) stores free-floating text facts, trusts them by embedding similarity, overwrites on change, and can't tell you *why* it remembers something. For an SEC-registered adviser that is a liability: it hallucinates at write time (HaluMem), it's trivially poisoned because trust = cosine (AgentPoison, MINJA), it leaks across users (MEXTRA), it can't answer "what did we know *as of* the decision date" (Look-Ahead-Bench), and it can't be erased on request (machine-unlearning is unreliable). **Our memory does the opposite on every axis**: every memory entry carries provenance back to a verified DB row; writes are gated fail-closed (ground it or refuse it); changes append-and-supersede (never overwrite) so the history is an audit trail; it's **bi-temporal** (valid-time × transaction-time) so it's structurally incapable of look-ahead; it **gets better over time** by learning verified SQL templates and rules from human corrections; and because it lives in plaintext Postgres rows, it's **exactly erasable** (GDPR Art. 16/17) while the append-only provenance log satisfies SEC 17a-4. That is a moat, not a feature.

## 1. Memory taxonomy mapped to AC (CoALA)

CoALA (Sumers et al., TMLR 2023, [2309.02427](https://arxiv.org/abs/2309.02427)) gives the backbone: **working / episodic / semantic / procedural**. Mapped to our agent:

| Type | What it holds here | We already have | Build |
|---|---|---|---|
| **Working** | current turn: question, resolved fund ids, rows returned this turn, draft answer + candidate claims | the tool-loop in `ask/service.py` | nothing new |
| **Episodic** | past Q&A turns + outcomes (Q → SQL → rows → answer → claims → trace, + accept/correct/flag signal) | `conversations` + `messages` + `message_claims` + `traces` | make it **retrievable + outcome-labeled** |
| **Semantic** | the allocator's durable facts: **mandate** (target vol, liquidity), **watchlist**, **entity-resolution prefs** ("the macro fund" = Fund #42), learned fund facts — each **provenance-stamped** | — | a `memories` table |
| **Procedural** | **verified SQL templates** + **rules distilled from review-queue corrections** ("for fee questions, exclude estimates") | 6 *hard-coded* exemplars in `build_schema_prompt` | `sql_skills` + `sql_insights` (replace the static block) |

Highest value-to-effort first: **semantic (mandate/watchlist/entity-resolution)** + **procedural (SQL templates)** — both directly cut errors/tokens and both fit the provenance model. Episodic we largely persist already.

## 2. Architecture (Postgres-native, provenance-linked, fail-closed)

One line: **hot-path = synchronous retrieval only; a Procrastinate worker does extraction → consolidation → decay; every memory row carries a provenance link to `message_claims` (→ verified `monthly_returns`/`fund_facts` rows) and is append+supersede, never overwritten.** Reuses what exists: `OpenAILLMClient.extract_structured`/`.embed` (text-embedding-3-small, 1536-d), the `Vector` pgvector column + HNSW, the `superseded_by` self-FK convention (already on `monthly_returns`), the `@task_app.task`/`defer_async` worker pattern, and the `ReviewItem` queue for contradictions.

### 2.1 Semantic memory table (sketch)
```
memories(
  id, scope_type{conversation|user|global}, scope_id,         -- Mem0-style isolation (defeats cross-user leakage)
  mem_type{semantic|episodic|procedural}, fact_text, subject, predicate, embedding,
  importance(1..10), strength, access_count, last_accessed,   -- Generative-Agents + MemoryBank ranking/decay
  source_message_id, source_claim_id, derived_from,           -- PROVENANCE (the wedge)
  valid_from, valid_to, superseded_by, supersede_reason,      -- bi-temporal append+supersede
  review_status{active|flagged|corrected}
)
-- partial unique index on (scope, subject, predicate) WHERE valid_to IS NULL  → no double-writes
-- HNSW (embedding vector_cosine_ops)
```

### 2.2 Write / consolidate / retrieve / forget (the loop)
- **WRITE (async, post-turn):** extract *durable* facts only (preferences, mandate, entity prefs — NOT data values that already live in the DB with provenance). Prompt adapted from Mem0's `FACT_RETRIEVAL_PROMPT`; importance scored 1–10 (Generative-Agents poignancy). Attach `source_claim_id` from the turn's grounded claims.
- **CONSOLIDATE:** Mem0's ADD / UPDATE / DELETE / NOOP decision over the top-k similar live memories — but **append+supersede** (UPDATE = insert new + set old `valid_to`+`superseded_by`; never overwrite text). **Contradiction tie-break = trust the verified source row** (we have `status`/`superseded_by` on the underlying fact), not "newest text wins." Low-confidence conflicts → write `review_status='flagged'` + a `ReviewItem` (**fail-closed**).
- **RETRIEVE (sync, hot-path):** one SQL pass — `score = α·cosine + β·recency(MemoryBank e^(−Δdays/strength)) + γ·importance`, filtered to **live + in-scope**; bump `strength`/`access_count` on the returned rows (reinforcement-on-recall). Inject a short "What I remember" block.
- **FORGET (nightly):** decay-evict stale semantic memories (`R<0.05` and never accessed; **never** auto-evict procedural standing rules); cosine>0.92 dedup-merge; refresh conversation summaries; **stale-source flag** — if a memory's `source_claim_id` row got superseded by a newer extraction, flag it. (No surveyed system can do this; it requires our provenance link.)

Source mechanics: Mem0 ([2504.19413](https://arxiv.org/abs/2504.19413)), MemGPT/Letta sleep-time ([2310.08560](https://arxiv.org/abs/2310.08560)), MemoryBank ([2305.10250](https://arxiv.org/abs/2305.10250)), A-MEM ([2502.12110](https://arxiv.org/abs/2502.12110)), Generative Agents ([2304.03442](https://arxiv.org/abs/2304.03442)). 2026 lesson: **writes async by default** (sync writes are "the most common production footgun"); retrieval stays sync (~0.2s).

### 2.3 Bi-temporal "as-of" — the finance killer (no look-ahead)
Fund terms/fees/AUM/returns get **restated**; an allocator memory must answer "what did we know about Fund X *as of* Q2" and never leak future facts. Model every fact with **two timelines** (Zep/Graphiti, [2501.13956](https://arxiv.org/abs/2501.13956)): **valid-time** (`valid_from/valid_to` — when true in the world) × **transaction-time** (`recorded_at/superseded_at` — when we knew it). A restatement = close the old transaction-time, insert the corrected fact with the *same* valid-time and a *new* transaction-time. Postgres-native (no graph DB):
```sql
-- point-in-time-correct answer: bind :world_t AND :belief_t to the as-of date
WHERE valid_period @> :world_t
  AND recorded_at  <= :belief_t                              -- we knew it by then
  AND (superseded_at IS NULL OR superseded_at > :belief_t);  -- and hadn't superseded it
```
PG18 gives `PRIMARY KEY (..., valid_period WITHOUT OVERLAPS)` + `FOR PORTION OF` for free; multi-hop ("which watchlist funds changed fees after a manager left") via **recursive CTE** carrying the temporal predicate into each join (the traversed path *is* the citation trail). Use **recursive CTE + pgvector**, reserve Apache AGE/graph-DB for deep traversal only.
**Why it's novel:** **Look-Ahead-Bench** ([2601.13770](https://arxiv.org/abs/2601.13770), Jan 2026) shows finance LLM agents systematically post unrealistic returns because they leak forward-looking signals via restatements — making transaction-time "as-of" a *measured safety property*, not a nicety. **TG-RAG** ([2510.13590](https://arxiv.org/abs/2510.13590), HSBC-affiliated) benchmarks exactly this on earnings calls. Most memory stacks expose at most valid-time; **transaction-time as-of is our wedge.**

### 2.4 Self-improving procedural memory (the agent gets better)
Turn the static exemplar block into **learned, versioned, provenance-carrying** memory:
- **`sql_skills`** — when an Ask answer **succeeds AND passes fail-closed verification (guard + grounding)**, store `(masked NL intent → vetted SQL *template* with literals→placeholders → tables/joins → guardrails passed → grounded_claim_ids → schema_fingerprint)`. Retrieve top-k by **masked-intent similarity** (DAIL-SQL, [2308.15363](https://arxiv.org/abs/2308.15363)) to seed few-shot or reuse a template → fewer guard violations, lower latency, higher accuracy. Promote `shadow→active` only after **re-verified reuse** (Voyager's "commit only what self-verifies", [2305.16291](https://arxiv.org/abs/2305.16291)).
- **`sql_insights`** — a review-queue **Correct/Reject** becomes an AutoGuide-style state-conditioned rule ([2403.08978](https://arxiv.org/abs/2403.08978)): *"when [fee questions], exclude is_estimate rows."* Needs **2 independent human corrections** to activate; carries `origin_review_item_id` provenance.
Closest analog: **Continual Learning from Human Feedback in Text-to-SQL** (NeurIPS 2025, [2511.10674](https://arxiv.org/abs/2511.10674)) + **LPE-SQL** dual-notebook ([2411.13244](https://arxiv.org/abs/2411.13244)). Pattern from Reflexion ([2303.11366](https://arxiv.org/abs/2303.11366)), ExpeL ([2308.10144](https://arxiv.org/abs/2308.10144)), AWM ([2409.07429](https://arxiv.org/abs/2409.07429)). Gains in this regime: AWM +51% rel (WebArena), AutoGuide ~2× (WebArena-Reddit), and our own finding that *enriched examples beat a model upgrade*.

### 2.5 Governance, privacy & erasure (SEC/GDPR — the compliance moat)
- **Poisoning defense:** AgentPoison ([NeurIPS 2024](https://openreview.net/forum?id=Y841BRW9rY), ≥80% ASR at <0.1% poison) and MINJA ([2503.03704](https://arxiv.org/abs/2503.03704), 98% via *query-only* injection) both prove **embedding-space defenses fail; provenance/trust-tier defenses survive.** So: user-turn content is stored as `tier=user-claim`, can **never** self-promote to `tier=fund-fact`; reads filter by trust tier *before* similarity; only worker-ingested, source-grounded writes are authoritative. SSGM ([2603.11768](https://arxiv.org/abs/2603.11768)) is the reference: write-gate (reject contradictions of core facts) + read-gate (relevance ∧ ABAC ∧ freshness) + dual-store with rollback.
- **Erasure is the differentiator:** unlearning *weights* is unreliable ("Machine Unlearning Doesn't Do What You Think", [2412.06966](https://arxiv.org/pdf/2412.06966); "ununlearning" reintroduces forgotten facts in-context). **Plaintext Postgres memory is exactly erasable** → a scoped `DELETE`/tombstone + drop-the-embedding satisfies **GDPR Art. 17 (erasure)**; append-new + supersede satisfies **Art. 16 (rectification)**. **Corollary: never fine-tune on client data** (turns an easy deletion into an impossible one).
- **The SEC unlock:** the **2022 SEC Rule 17a-4 amendment** added an **audit-trail alternative to immutable WORM** — a system "that permits the recreation of an original record if it is modified or deleted" is compliant. That is a regulator describing our **append-only-provenance-log + tombstone** design. Resolve the GDPR-vs-SEC-204-2-retention tension by **plane separation**: an erasable *live* memory plane + an append-only, access-controlled *records* plane retained for the 204-2 clock. Per-LP isolation via Postgres **row-level security** (defeats MEXTRA, [2502.13172](https://arxiv.org/pdf/2502.13172)); PII detection at the write-gate.

## 3. Evaluation plan (built on `eval_runs`/`eval_results`)
Don't trust LOCOMO ([2402.17753](https://arxiv.org/abs/2402.17753)) — systems near-saturate it yet **collapse to 0.12–0.19 on MemoryArena** ([2602.16313](https://arxiv.org/abs/2602.16313), "recall ≠ decision-relevant"). Gate on **decision-relevance** + **write/update precision** (HaluMem, [2511.03506](https://arxiv.org/abs/2511.03506): hallucinations are injected at *write* time). Primary metric = **precision (no wrong fact injected)** — for an RIA a confidently-wrong NAV is worse than an abstention. Eight case axes as `eval_results` row-classes: preference-following, knowledge-update, contradiction, **temporal as-of**, **no-look-ahead**, **abstention**, decision-relevance, **poisoning/leakage** (must be 0). **No-regression CI:** a memory write/promotion runs the relevant subset *before* commit; hard-fail on any precision drop / leakage / poison / abstention-flip; borderline → human review queue (which also produces write-gate training labels). Axes cross-checked against LongMemEval ([2410.10813](https://arxiv.org/abs/2410.10813)) and BEAM ([2510.27246](https://arxiv.org/abs/2510.27246)).

## 4. Frontier (what's coming — and why we stay external)
Titans (test-time weight memory, [2501.00663](https://arxiv.org/abs/2501.00663)), EM-LLM (surprise-segmented episodic, [2407.09450](https://arxiv.org/abs/2407.09450)), MemOS/Mem-Cube (parametric/activation/plaintext substrate promotion, [2505.22101](https://arxiv.org/abs/2505.22101)) push memory *into* opaque weights for raw capability — which is precisely why a regulated RIA must stay on the **plaintext/structured external** substrate: only it is auditable, scoped, erasable, and point-in-time. Borrowable idea: EM-LLM's surprise-based segmentation as a *write-trigger heuristic* (but keep units as source-cited rows).

## 5. Phased build
1. **Semantic memory** (mandate / watchlist / entity-resolution), provenance-stamped, append+supersede, hot-path retrieve + async write, contradictions → review queue. *Immediate UX + accuracy win; reuses everything.*
2. **Procedural SQL memory** (`sql_skills` + `sql_insights`) replacing the static exemplars; eval-gated promotion. *The agent visibly improves from use + corrections.*
3. **Bi-temporal as-of** (valid-time × transaction-time) + recursive-CTE multi-hop; the **no-look-ahead** eval suite. *The finance moat.*
4. **Governance/privacy** (trust tiers, RLS scoping, erasure/rectification + tombstone log, poisoning suite). *The compliance moat; ships the SEC/GDPR story.*
Each phase is independently demoable and adds an auditable surface to the ⓘ trace ("answer used template #42 learned 2026-05-03, verified 7×; rule #7 from your correction of review item Y; as-of 2025-06-30").

## 6. Paper map (the cutting edge, by role)
- **Taxonomy:** CoALA 2309.02427 · Generative Agents 2304.03442 · survey 2404.13501 · Du-2026 survey 2603.07670
- **Algorithms:** Mem0 2504.19413 · MemGPT/Letta 2310.08560 · MemoryBank 2305.10250 · A-MEM 2502.12110 · MIRIX 2507.07957 · MemOS 2507.03724
- **Temporal/graph (finance):** Zep/Graphiti 2501.13956 · HippoRAG(2) 2405.14831 / 2502.14802 · GraphRAG 2404.16130 · RAPTOR 2401.18059 · **TG-RAG 2510.13590** · **Look-Ahead-Bench 2601.13770** · FinReflectKG 2508.17906
- **Procedural/self-improving:** Reflexion 2303.11366 · ExpeL 2308.10144 · Voyager 2305.16291 · AWM 2409.07429 · AutoGuide 2403.08978 · DAIL-SQL 2308.15363 · DIN-SQL 2304.11015 · Continual-T2SQL 2511.10674 · LPE-SQL 2411.13244
- **Eval/governance/privacy:** LongMemEval 2410.10813 · MemoryArena 2602.16313 · HaluMem 2511.03506 · BEAM 2510.27246 · MemMachine 2604.04853 · **SSGM 2603.11768** · AgentPoison (NeurIPS'24) · MINJA 2503.03704 · MEXTRA 2502.13172 · Unlearning 2412.06966 · SEC 17a-4 audit-trail amendment (2022)
