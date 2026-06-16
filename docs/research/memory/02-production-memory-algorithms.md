# Memory Research Brief 2 — Production Memory System Algorithms (WRITE / CONSOLIDATE / RETRIEVE / FORGET)

> Facet 2 of 5. Mechanism-level survey + a concrete implementable design for our stack (FastAPI + OpenAI + Postgres/pgvector + Procrastinate).

## 1. Per-system mechanism cards

### Mem0 (arXiv 2504.19413; repo mem0ai/mem0) — closest match to what we should build
- **WRITE (extraction):** input = latest message pair + an async-maintained running summary `S` + last 10 messages → `FACT_RETRIEVAL_PROMPT` ("Personal Information Organizer"), strict JSON `{"facts":[...]}`, `[]` when nothing salient, only from user/assistant (not system) messages. Swappable for domain few-shot.
- **CONSOLIDATE (the core decision):** retrieve top **s=10** similar existing memories; one LLM tool-call chooses **ADD / UPDATE / DELETE / NONE** per fact. `DEFAULT_UPDATE_MEMORY_PROMPT`: UPDATE keeps the same id + records `old_memory` (e.g. "likes cricket" + "loves cricket with friends" → richer text, same id); DELETE on contradiction ("loves pizza" + "dislikes pizza"); memories passed as numbered `{id,text}` list.
- **Graph variant (Mem0^g):** entity nodes + labeled relationship triplets `(v_s, r, v_d)`; similarity-threshold node reuse; **LLM marks superseded relationships invalid rather than deleting** (history kept — same as our `superseded_by`).
- **FORGET:** none explicit; emergent from DELETE/invalidate.
- **Numbers (LOCOMO):** +26% over OpenAI memory; **p95 1.44s vs 17.1s full-context (~91% lower); ~1,764 vs ~26,000 tokens (~90% fewer).** Mem0 2026: LoCoMo 92.5, LongMemEval 94.4, BEAM-1M 64.1; gains concentrate on temporal (+29.6) + multi-hop (+23.1). **`async_mode=True` is the default — sync writes are "the most common production footgun."** Scopes by user_id/agent_id/run_id.
- Prompts: github.com/mem0ai/mem0/blob/main/mem0/configs/prompts.py

### MemGPT / Letta (arXiv 2310.08560)
- **Hierarchy:** main context (system + editable core-memory blocks + FIFO queue) vs external (recall = full history searchable; archival = vector DB).
- **Self-editing tools:** `core_memory_append/replace`, `archival_memory_insert`, `archival_memory_search`/`conversation_search` (paginated).
- **Consolidate/forget (queue manager):** at a memory-pressure fraction, flush FIFO + write a recursive summary back to context (evicted msgs stay in recall).
- **Heartbeat loop:** `request_heartbeat=true` re-schedules the processor immediately → chains steps without user input; enables background work.
- **Sleep-time agents (Letta 2025):** a background agent shares the primary's memory blocks, runs every **N=5 steps** (`sleeptime_agent_frequency`), distills "learned context" into shared blocks. *This is the canonical hot-path-response + async-consolidation split — our Procrastinate worker's role.*

### MemoryBank (arXiv 2305.10250, AAAI'24) — the explicit decay law
- **FORGET formula:** Ebbinghaus **R = e^(−t/S)**, R∈(0,1], t = time since last reinforcement, S = memory strength (int). **On recall: S += 1, t resets to 0.** Frequently-recalled → slow decay; never-recalled → decays to 0. Use R as a *ranking multiplier* (evict below small ε). Authors call it "exploratory and highly simplified."
- **WRITE:** timestamped logs → daily event summaries → global summary + per-user personality.

### A-MEM (arXiv 2502.12110, NeurIPS 2025; repo agiresearch/A-mem)
- Note `m_i = {content, time, keywords, tags, context, embedding, links}`; construction prompt extracts keywords/context/tags (≥3 each).
- **Link generation + memory evolution:** on insert, retrieve k=5 neighbors; an evolution LLM call may rewrite neighbors' `context`/`tags` (`should_evolve`, `actions`, `suggested_connections`...). Memory is an actively-maintained network.

### Generative Agents (arXiv 2304.03442) — the canonical retrieval score
**score = α_rec·recency + α_imp·importance + α_rel·relevance**, α=1/1/1. recency = exp decay factor **0.995** over hours-since-last-retrieval; relevance = cosine; importance = LLM 1–10 poignancy at write ("1 = brushing teeth … 10 = a break-up"). All three min-max normalized to [0,1].

### Zep / Graphiti (arXiv 2501.13956) — bi-temporal KG (auditability gold standard)
- 4 timestamps/edge: `t_valid`/`t_invalid` (world) + `t'_created`/`t'_expired` (system). Edge invalidation = close old window, never delete. As-of = filter edges where query time ∈ `[t_valid, t_invalid)`.
- **DMR 94.8%; LongMemEval +15.2/+18.5 pts @ ~90% less latency.** No Postgres backend (Neo4j/FalkorDB/Neptune) — reimplement the 4-timestamp semantics in Postgres.

### LangMem / LangGraph (LangChain)
- First-class **semantic / episodic / procedural** APIs over a storage-agnostic `BaseStore` (Postgres in prod).
- **Two formation modes:** hot-path tools (`create_manage_memory_tool`, `create_search_memory_tool`) vs a background manager (`ReflectionExecutor` defers + debounces). Adopt this split.

## 2. Comparison axes
- **Hot-path vs background:** 2026 consensus = **async writes by default** (sync writes add user-visible latency); retrieval stays sync (~0.2s). Our plan: sync read, async write/consolidate in Procrastinate.
- **Storage shape:** flat-vector (cheapest, ~1.8k tok/conv — our baseline) vs note-graph (relationships/multi-hop, +LLM call) vs summary-tree (history compression, lossy for specifics).
- **Update-in-place vs append+supersede:** in-place is compact but *destroys history* (bad for audit). **Append+supersede is mandatory for auditable memory** — "UPDATE" = insert new + mark old superseded (our `monthly_returns.superseded_by` pattern).
- **Cost:** flat-vector async ≈ 1.8k–6.9k tok/query, p95 read ~0.2s; full-context ≈ 26k tok, ~17s; graph/bi-temporal ≈ 2× tokens + an LLM call.

## 3. Concrete design for OUR stack (Postgres + pgvector + Procrastinate)

**One line:** hot-path = sync retrieval only; a Procrastinate job does extraction → consolidation (ADD/supersede/NOOP) → decay; every memory row carries a provenance link to `message_claims` and is append+supersede. Reuses `OpenAILLMClient.extract_structured`/`.embed` (text-embedding-3-small, 1536-d), the `Vector` pgvector column, the `superseded_by` convention, and the `@task_app.task`/`defer_async` worker pattern.

### Schema (`app/adapters/orm.py`)
```python
class Memory(Base, TimestampMixin):
    __tablename__ = "memories"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=_uuid)
    # scope (Mem0-style isolation — #1 defense vs cross-user leakage)
    scope_type: Mapped[str] = mapped_column(Text, default="conversation")  # conversation|user|global
    scope_id:   Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    # content
    mem_type: Mapped[str] = mapped_column(Text, default="semantic")  # semantic|episodic|procedural
    fact_text: Mapped[str] = mapped_column(Text)
    subject:   Mapped[str | None] = mapped_column(Text)   # normalized entity key (dedup)
    predicate: Mapped[str | None] = mapped_column(Text)
    embedding: Mapped[Any | None] = mapped_column(Vector(EMBED_DIM), nullable=True)
    # ranking (Generative-Agents + MemoryBank)
    importance: Mapped[int] = mapped_column(Integer, default=5)   # 1..10 poignancy
    strength:   Mapped[int] = mapped_column(Integer, default=1)   # MemoryBank S; ++ on recall
    access_count: Mapped[int] = mapped_column(Integer, default=0)
    last_accessed: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # PROVENANCE (the differentiator)
    source_message_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("messages.id"))
    source_claim_id:   Mapped[uuid.UUID | None] = mapped_column(ForeignKey("message_claims.id"))
    derived_from:      Mapped[dict] = mapped_column(JSONB, default=dict)  # {extraction_call_id, neighbor_ids, op}
    # bi-temporal supersession (Zep; mirrors monthly_returns.superseded_by)
    valid_to:      Mapped[datetime | None] = mapped_column(DateTime(timezone=True))   # NULL = live
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("memories.id"))
    supersede_reason: Mapped[str | None] = mapped_column(Text)  # contradiction|refinement|manual_correction
    review_status: Mapped[str] = mapped_column(Text, default="active")  # active|flagged|corrected
# partial unique: (scope_type, scope_id, subject, predicate) WHERE valid_to IS NULL
# HNSW (embedding vector_cosine_ops)
```

### Extraction prompt (Procrastinate job, after a turn)
Extract ONLY durable/reusable facts (preferences, standing instructions, durable entity facts, aliases, recurring intent). DO NOT extract specific data values that already live in the DB with provenance, or assistant explanations, or chit-chat. Return `{subject, predicate(snake_case), fact_text(1 sentence), mem_type, importance 1-10}` or `{"facts":[]}`. Pass the turn's grounded claims (with `message_claims.id`) so a derived memory can attach `source_claim_id`.

### Update-vs-insert + contradiction
For each fact: embed → deterministic dedup on `(scope, subject, predicate)` → retrieve top s=5–10 live → one LLM tool-call (Mem0 semantics, append+supersede): ADD (insert live), UPDATE/refine (insert richer + set old `valid_to`/`superseded_by`, reason=refinement), DELETE/contradict (set old `valid_to`/`superseded_by`, reason=contradiction), NOOP (bump strength/access). **Provenance-aware tie-break:** prefer the memory whose `source_claim_id` points to the more recent/higher-status fact row — resolve by *trusting the verified source row*, not "newest text wins." Low-confidence conflicts → `review_status='flagged'` + a `ReviewItem` (fail-closed).

### Retrieval SQL (hybrid: similarity × recency × importance)
```sql
SELECT m.id, m.fact_text, m.subject, m.predicate, m.source_claim_id,
       (1 - (m.embedding <=> :q)) AS relevance,
       exp(-extract(epoch FROM (now()-m.last_accessed))/86400.0/GREATEST(m.strength,1)) AS recency,
       (m.importance/10.0) AS importance
FROM memories m
WHERE m.valid_to IS NULL AND m.review_status <> 'corrected'
  AND (m.scope_type='global'
       OR (m.scope_type='user' AND m.scope_id=:user_id)
       OR (m.scope_type='conversation' AND m.scope_id=:conversation_id))
ORDER BY (1.0*(1-(m.embedding <=> :q))
        + 0.5*exp(-extract(epoch FROM (now()-m.last_accessed))/86400.0/GREATEST(m.strength,1))
        + 0.5*(m.importance/10.0)) DESC
LIMIT 8;
```
Then `UPDATE memories SET strength=strength+1, access_count=access_count+1, last_accessed=now() WHERE id = ANY(:returned_ids)` (reinforcement-on-recall). Weights start 1/1/1; down-weight recency/importance to ~0.5 (relevance should dominate for an analyst).

### Consolidation/forget job (Procrastinate)
- Per-turn writer (deferred): runs extraction→consolidation (async — zero hot-path latency).
- Nightly maintenance (cron): **decay-evict** (`R<0.05` + `access_count=0` + semantic only — never auto-evict procedural) by soft-retire; **dedup/merge** (cosine>0.92); **summary refresh**; **stale-source check** (if a memory's `source_claim_id` → underlying row got superseded, flag `review_status='flagged'` — no surveyed system can do this).

### Auditability surface
Every Memory carries `source_message_id` + `source_claim_id` + `derived_from.extraction_call_id`; supersession is append-only → render "what → which turn → which grounded claim/source row → version history → a 'this is wrong' button" (sets `review_status='corrected'`, supersedes, writes a `ReviewItem`).

## 4. Pitfalls + avoidance
- **Bloat → accuracy collapse:** add-all → >2,400 records, 13% accuracy; selective at 248 → 39%. Avoid: extract durable only, dedup at write, decay-evict, cap injected at LIMIT 8.
- **Stale facts:** append+supersede with `valid_to`; recency decay demotes unreinforced; stale-source flag.
- **Wrong-merge:** never hard-delete (supersede, reversible); low-confidence contradictions → ReviewItem; resolve by trusting the source row.
- **Hot-path latency:** writes async; only ~0.2s vector read is sync.
- **Cross-context leakage:** mandatory scope filter (Mem0 isolation).
- **Temporal confusion:** bi-temporal `valid_to` + `superseded_by`.
- **Procedural-rule erosion:** never auto-evict procedural; surface every turn.
- **No measurement:** add eval cases (eval_runs/eval_results) for preference-following, knowledge-update, contradiction, temporal, abstention.

**Codebase integration:** Memory table → `app/adapters/orm.py` (reuse `Vector(1536)`, `TimestampMixin`, `superseded_by`); jobs follow `@task_app.task`/`defer_async` in `app/features/pipeline/tasks.py`; LLM/embedding via `OpenAILLMClient` in `app/adapters/llm.py`; contradiction-review via `ReviewItem`; new Alembic migration alongside `0001_initial.py`.
