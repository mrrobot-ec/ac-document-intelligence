# Memory Research Brief 4 — Procedural / Self-Improving Memory (the agent gets better)

> Facet 4 of 5. How an agent learns from its own experience — and a concrete design for a **procedural memory of verified SQL templates** + an **insight store** fed by the review queue. The Ask agent (`ask/service.py`) currently hard-codes 6 question→SQL exemplars in `build_schema_prompt` — that static block becomes a *learned* procedural memory.

## 1. Papers / systems

- **Reflexion** (NeurIPS 2023, arXiv 2303.11366) — Actor + Evaluator + Self-Reflection loop; verbal self-critique appended to an episodic buffer (Ω=1–3) and injected into the next attempt. No weight change — the "policy update" is text. HumanEval pass@1 **80.1→91.0**; ALFWorld +22; HotpotQA +20%. *= our reflect-on-correction half.*
- **ExpeL** (AAAI 2024, arXiv 2308.10144; LeapLabTHU/ExpeL) — two offline-built artifacts, no fine-tuning: an **experience pool** of *successful* trajectories (retrieved by task-similarity kNN) + **insights** induced by comparing success-vs-failure pairs, maintained with **ADD/EDIT/UPVOTE/DOWNVOTE**. Transfer: FEVER 63→70. *Canonical blueprint — store verified successful trajectories + distill insights.*
- **Voyager** (arXiv 2305.16291; MineDojo/Voyager) — automatic curriculum + a **skill library of executable code** (embedding-indexed by docstring, retrieved + composed) + iterative prompting with self-verification; **only commit code that self-verifies**. 3.3× more items, milestones up to 15.3× faster. *A verified SQL template is a "skill"; our fail-closed guard + grounding = self-verification gate.*
- **Agent Workflow Memory (AWM)** (arXiv 2409.07429; zorazrw/agent-workflow-memory) — induce reusable **workflows** (NL description + action subseq with **example values abstracted to placeholders**) from *successful* trajectories; offline + online variants. WebArena **23.5→35.5% (+51% rel)**; Mind2Web cross-task 36.2→45.1%; gains widen with train/test gap. *Placeholder abstraction: store the template (`month={m}`), not the literal.*
- **AutoGuide** (NeurIPS 2024, arXiv 2403.08978) — **contrastive** state-conditioned guidelines: "When [context], you should [action]"; retrieve top-k matching current state. ALFWorld 54.5→79.1; WebShop 35→46; WebArena-Reddit 21.8→47.1. *Exact shape of our insight store — a correction → "for fee questions, exclude is_estimate rows", injected only for matching questions.*
- Self-evolving surveys (arXiv 2605.06716, 2512.16301, 2604.08224): skill memory lifecycle = **induction → reuse → refinement**; explicit (editable NL/code) vs implicit (weights); failure modes = error accumulation, staleness, retrieval contamination. *We want explicit, editable, versioned (auditable).*

### Learning Text-to-SQL from experience (1:1 with the Ask agent)
- **DAIL-SQL** (VLDB 2024, arXiv 2308.15363; BeachWang/DAIL-SQL) — retrieval-augmented exemplar selection: rank by **masked-question similarity** (mask domain tokens → match on intent/structure) **+ predicted SQL-skeleton similarity**; compact pairs. Spider-dev **83.1% EX** few-shot, **86.6%** test w/ self-consistency, ~1,600 tok/q. *Retrieve exemplars by masked-intent, rank by SQL shape too.*
- **DIN-SQL** (NeurIPS 2023, arXiv 2304.11015) — decompose + **self-correction** module. ~+10% over few-shot; Spider 79.9→85.3; BIRD 55.9%.
- **Continual Learning of Domain Knowledge from Human Feedback in Text-to-SQL** (NeurIPS 2025, arXiv 2511.10674) — **closest analog**: distill NL human feedback on wrong SQL into reusable knowledge in **structured memory** ({question, wrong SQL, corrected SQL, distilled rule, affected tables}), retrieve by question-embed + schema-match, prepend as rules/examples. **Procedural Agent variant (rules from failed-query feedback) = largest accuracy gains + error reduction on BIRD-Dev.** (Exact %s not cleanly extractable from PDF — cite direction, pull the table before quoting.)
- **LPE-SQL** (arXiv 2411.13244) — **dual-store**: Correct Notebook (verified Q→SQL + reasoning) + Mistake Notebook (failures + reflection tips); grows during eval; FAISS retrieval w/ tunable mix. **BIRD: Llama-3.1-70B 61.22% > 405B 59.18%; +4.96% from in-domain accumulation.** *Smaller model + experience notebooks beats a much bigger model — the memory is worth more than a model upgrade at our scale.*
- Execution-feedback RL (context only — we don't train): ReEx-SQL (Spider 88.8, BIRD 64.9, arXiv 2505.12768); Progress-SQL (2606.06825). *We get the same signal (execution + verification) but spend it on in-context templates, weights-frozen + auditable.*
- **Semantic caching of SQL** (arXiv 2507.07061, 2510.26835) — match new NL to past by embedding cosine ≥ threshold, reuse cached SQL; ~92% hit @ 85% correct-rejection. **Cache the *template*, not the result — fund data mutates.**

## 2. The pattern (why it beats a static prompt)
Three-part loop across all systems: (1) **write-on-verified-success** (env reward / self-verification / execution+gold — for us, **fail-closed guard + grounding**); (2) **retrieve top-k by intent similarity, inject as few-shot/templates**; (3) **reflect failures (+ contrasts) into compact insights/guidelines**. Measured gains: AWM +51% rel; AutoGuide ~2×; DAIL-SQL → 86.6% via *selection*; LPE-SQL 70B beats 405B. Targeted exemplars > clever generic retrieval > bigger model (research-09: enriched schema+examples+execution-feedback moved ISE 38.5→~88.5; Lloyds 80→86.1 from synonyms/examples — "bigger than swapping LLM"). Verbal/explicit memory is **auditable + correctable** (the differentiator). Compounds + cuts cost/latency.

## 3. Design for OUR agent

Two cooperating **auditable, versioned** stores, gated so nothing is written unless it passed fail-closed verification.

### New tables (Alembic; uuid4 PKs, JSONB, Vector(1536))
```python
class SqlSkill(Base, TimestampMixin):           # verified SQL templates (ExpeL/Voyager/AWM ∘ DAIL-SQL)
    id; intent_text; intent_masked;             # DAIL-SQL: fund/date/month → {FUND}/{YEAR}/{MONTH}
    intent_embed: Vector(1536)                  # embed(intent_masked) — retrieval key
    sql_template;                               # AWM placeholders: literals → {year},{month},{strategy},{fund}
    tables_used: JSONB; guardrails: JSONB;      # {tables,joins} from sqlglot; {single_select,allowlisted,limit,readonly}
    answer_shape;                               # single_row|ranked_list|aggregate
    source_message_id→messages; source_trace_id→traces; grounded_claim_ids: JSONB;  # provenance
    schema_fingerprint;                         # hash of allowlisted DDL at write (staleness gate)
    version; status{active|shadow|retired}; upvotes; downvotes; superseded_by→sql_skills

class SqlInsight(Base, TimestampMixin):         # rules from review-queue corrections (AutoGuide/Reflexion)
    id; condition;                              # AutoGuide "when": "questions about management fees"
    rule;                                       # "...exclude rows where is_estimate=true"
    scope_tables: JSONB; condition_embed: Vector(1536)
    origin_review_item_id→review_items; origin_kind{corrected|rejected|accepted}
    support; contradictions; status{proposed|active|retired}; version
```

### Retrieval (replaces the static exemplar block in `build_schema_prompt`)
1. **Mask** the question (funds via aliases, year/month/strategy → placeholders) → embed.
2. **Top-k=3–5 skills** by `intent_embed` cosine among `status='active'` AND `schema_fingerprint=current`; tie-break `upvotes−downvotes`. Inject as DAIL-SQL `-- intent → template` shots (keep existing exemplars as cold-start floor).
3. **Top-m=3 insights** by `condition_embed` filtered to `scope_tables` overlapping the target tables (AutoGuide context-match — not global). Render as a LEARNED RULES block.
4. **(Optional) semantic-cache fast path:** cosine ≥ ~0.97 + current fingerprint → bind template, skip the LLM loop. **Always re-execute live** (never reuse a cached result).

### Write-on-success loop (end of `answer`, gated by the verifier)
When the run **succeeded** (`any(r.ok)`) AND **grounded** (`grounded` claims, not `unverified`): take last successful guard-validated `safe_sql` → **abstract literals → placeholders** via sqlglot (you already walk the AST) → **de-dup** (intent cosine>0.95 + identical template → `upvotes+=1`, else insert `status='shadow'`) → stamp guardrails/fingerprint/grounded_claim_ids/trace → **promote shadow→active only after ≥N distinct re-verified reuses** (`upvotes≥N, downvotes=0`).

### Reflect-on-correction (hook `ReviewService.resolve`)
On **corrected/rejected**: contrastive prompt → one state-conditioned rule (condition over intent/scope_tables) → insert `SqlInsight` `status='proposed'` with `origin_review_item_id` → de-dup/reinforce (`support+=1`); **promote proposed→active at support≥2** (two independent human corrections make a rule). `rejected`-origin can DOWNVOTE a conflicting skill.

### Eval-harness loop (prove it works)
Add `suite='ask'` (NL → expected-rows/answer goldens). A/B **memory-off vs on**; persist deltas to `eval_runs.scores`; track accuracy, guard-violation rate, turns/latency, cost. **Regression-gate promotions** (no eval regression before shadow→active or proposed→active); record the **memory-snapshot id** in `prompt_versions` for reproducibility. ⓘ trace shows "answer used template #42 (learned 2026-05-03, verified N×) + rule #7 (from correction of review item Y)."

## 4. Pitfalls + gates
| Pitfall | Gate |
|---|---|
| Stale template after schema migration | `schema_fingerprint`; exclude when ≠ current; Alembic post-migrate hook bulk-retires |
| Over-reliance on a bad exemplar | shadow→active only after ≥N verified reuses; downvotes retire; eval-regression gate; cap k |
| Error accumulation | write only on verified success (grounded + guard); insights need ≥2 human corrections; versioned + reversible |
| Verification gaming (passes guard but wrong) | require groundability (cited ids) + arithmetic consistency (`verification.ytd_check`); periodically re-execute active skills + DOWNVOTE drift; humans-in-loop via review queue |
| Conflicting rules | conflict detection on `condition_embed` overlap; surface to review queue, don't silently pick |
| Cache stale data | cache template only; always re-execute live; high cosine threshold + fingerprint |
| PII via stored intent | store **masked** intent as retrieval key; same access controls as `message_claims` |

**Files to touch:** `ask/service.py` (retrieval in `build_schema_prompt`; write-on-success in `answer`), `review/service.py` (reflect in `resolve`), `orm.py` (+SqlSkill, SqlInsight), Alembic migration (+retire-on-migrate hook), `evals/runner.py` (+`suite='ask'`, snapshot versioning, promotion gate).
