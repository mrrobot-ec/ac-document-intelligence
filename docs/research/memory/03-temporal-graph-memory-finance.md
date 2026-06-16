# Memory Research Brief 3 — Graph-Structured & Temporal Memory, with a Finance Point-in-Time Emphasis

> Facet 3 of 5. Graph + bi-temporal memory mechanisms and point-in-time correctness for an allocator. **The through-line: "what did we know about Fund X *as of* Q2 2025" is a bi-temporal query; restatements are supersession; a 2026 benchmark proves finance agents leak future knowledge without this.**

## 1. Papers / systems

### HippoRAG (NeurIPS 2024, arXiv 2405.14831; OSU-NLP-Group/HippoRAG)
Hippocampal indexing: offline OpenIE → schemaless KG ("hippocampal index") + synonymy edges. Query: extract entities → seed nodes → **Personalized PageRank** diffuses mass to multi-hop-connected passages → rank. **One PPR pass = multi-hop without iterative LLM calls.** R@2/R@5: 2WikiMultiHop **70.7/89.1** (vs 59.2/68.2, +11–20), MuSiQue 40.9/51.9, HotpotQA 60.5/77.7 (slightly *below* — single-hop doesn't benefit). ~10–30× cheaper / 6–13× faster than iterative IRCoT. **Lesson: graph helps for connected/bridge questions, not corpus size.**

### HippoRAG 2 (ICML 2025, arXiv 2502.14802)
Fixes HippoRAG 1's factual-recall regression by **adding passage nodes into the KG** (dense–sparse graph), deeper query→triple linking, a recognition-memory filter, online LLM loop. **Associative QA F1 +7** over NV-Embed-v2; MuSiQue F1 51.9 (vs 44.8); 2Wiki R@5 90.4% (+13.9). Unifies factual + sense-making + associative. *"Passages as first-class nodes so traversal and direct lookup coexist" = exactly the hybrid CTE+pgvector design.*

### GraphRAG (Microsoft, arXiv 2404.16130; microsoft/graphrag)
LLM extracts entities+relationships → KG → **Leiden hierarchical community detection** → LLM pre-summarizes every community. **Global search** = map-reduce over community summaries (corpus-level themes flat RAG can't do); **local search** = entity vector match → traverse neighbors + parent summaries. Wins on global/aggregative sense-making; indexing is LLM-heavy and updates need re-summarization.

### RAPTOR (ICLR 2024, arXiv 2401.18059; parthsarthi03/raptor)
Recursive: embed → UMAP → GMM soft-cluster (BIC) → LLM summarize → next layer. Retrieval: **collapsed tree** (flatten all levels) wins (~2000-token budget). QuALITY **82.6%** (HARD 76.2) SOTA; QASPER F1 55.7. Hierarchy without an entity graph — good for "summarize my watchlist's fee landscape", no relational traversal.

### Zep / Graphiti (arXiv 2501.13956; getzep/graphiti) — production bi-temporal KG
4 timestamps/edge: **valid time** (`t_valid`/`t_invalid` — world) × **transaction time** (`t'_created`/`t'_expired` — system). Edge invalidation = close old window, never delete; "new info prioritized." As-of = filter `[t_valid,t_invalid)` (valid-time) or filter T′ (transaction-time — the look-ahead guard). DMR **94.8/98.2%**; LongMemEval **+15.2/+18.5 pts** @ ~90% less latency, ~1.6k vs ~115k tokens. Backends: Neo4j/FalkorDB/Neptune (**no Postgres** — reimplement the 4-timestamp model).

### TG-RAG (arXiv 2510.13590; HKUST + **HSBC**) — temporal-graph RAG, finance-benchmarked
Bi-level: lower = Temporal KG with **quadruples (e1,e2,rel,timestamp)** — *parallel time-stamped edges for the same entity pair at different times* (graph-native `superseded_by`; fixes "embedding indistinguishability" where "$Y1 in 2021" vs "$Y2 in 2022" embed identically). Upper = hierarchical time graph (year→quarter→month→day, each a summary). Retrieval: extract temporal expr → align to time nodes → top-K edges → **filter to temporal scope** → PPR on filtered subgraph. Updates ~15× cheaper than GraphRAG. **ECT-QA (480 earnings calls): Specific QA 0.599/0.493 vs GraphRAG 0.405/0.371; abstract 88.9% win.** Ablation: removing temporal retrieval drops 0.599→0.382 (biggest contributor). *Closest published system to our design.*

## 2. Multi-hop: when graph beats flat vector
Allocator example: *"which of my watchlist funds changed fees after a manager departure?"* — a join across fund→manager(tenure)→fee(effective) with a temporal-ordering + set constraint. Flat-vector fails: answer in no single chunk; embedding indistinguishability; needs iterative retrieval. Graph wins: HippoRAG PPR composes in one pass (the 2Wiki +11–20 regime); explicit traversal (recursive CTE/Cypher) is deterministic + auditable (the traversed path = the citation trail). **Cost:** indexing LLM-heavy for *unstructured* data (near-zero for our *structured* tables — already a graph via FKs); recursive CTEs ~40× faster than Apache AGE at 2–3 hops; allocator questions are shallow (2–4 hops) = the CTE sweet spot. **Decision rule:** pgvector for "find the passage about X"; graph traversal for "compose facts across connected entities with constraints."

## 3. The bi-temporal model + why it kills look-ahead bias
Two axes (SQL:2011 bitemporal): **valid time** (`valid_from`,`valid_to` — when true in the world) × **transaction time** (`recorded_at`,`superseded_at` — when we knew it). A restatement (admin republishes April's return in June): close old transaction-time (`superseded_at=now`, `superseded_by=new`), insert corrected fact with **same valid-time** (April) + **new transaction-time** (June). Two correct answers: valid-time-as-of-April-asked-today → restated value; transaction-time-as-of-May-31 → original (restatement didn't exist in records).

**Look-ahead bias** = using info not yet available at the decision date. Three flavors, all solved by transaction-time: restatement bias (filter `recorded_at <= as_of`), survivorship bias (closed fund persists via valid-time, never deleted), future-knowledge leakage (valid-time `[valid_from,valid_to)` excludes facts whose validity hadn't begun).

**Look-Ahead-Bench (arXiv 2601.13770, Jan 2026)** — first standardized benchmark; anchors queries to a historical date; finding: **LLM trading/analysis agents systematically beat realistic baselines → they access forward-looking signals** (earnings/dividend/corporate-action from later periods contaminate historical reconstructions). Calls out "point-in-time datasets frequently contain restatements and corrections that blur temporal boundaries." Prescribed mitigations = our architecture (temporal segmentation, reconstruct to only info available at query date, validate RAG retrieval against temporal boundaries). **A memory that can't answer a transaction-time AS OF query is unsafe by construction for finance — our strongest external justification.**

(Half-open `[valid_from, valid_to)` per SQL:2011 — adjacent periods snap together.)

## 4. Postgres-native design (no separate graph DB)
PG18 + recursive CTEs + existing `superseded_by` get ~all the way:

### Bi-temporal columns
```sql
CREATE TABLE fund_term (
  id bigint GENERATED ALWAYS AS IDENTITY, fund_id bigint REFERENCES fund(id),
  term_type text, value_num numeric, value_text text,
  valid_period  tstzrange NOT NULL,                 -- [valid_from, valid_to)
  recorded_at   timestamptz DEFAULT now(),          -- transaction time
  superseded_at timestamptz, superseded_by bigint REFERENCES fund_term(id),
  provenance_id bigint REFERENCES provenance(id),
  PRIMARY KEY (fund_id, term_type, valid_period WITHOUT OVERLAPS)  -- PG18 temporal PK
);
```
PG18: `PRIMARY KEY (..., valid_period WITHOUT OVERLAPS)` (GiST, rejects overlapping windows), temporal FKs (`REFERENCES ... PERIOD`), `UPDATE/DELETE ... FOR PORTION OF valid_period FROM a TO b`. **PG does NOT have native `AS OF SYSTEM TIME` (transaction-time time-travel)** → implement explicitly with `recorded_at`/`superseded_at` predicates (preferred for auditability) or the `periods` extension (github.com/xocolatl/periods).

### The AS OF query (both axes)
```sql
SELECT * FROM fund_term
WHERE valid_period @> :world_t::timestamptz          -- world-period contains :world_t (valid-time)
  AND recorded_at  <= :belief_t                      -- we knew it by :belief_t (txn-time)
  AND (superseded_at IS NULL OR superseded_at > :belief_t);  -- and hadn't superseded it
```
For point-in-time correctness bind `:world_t` AND `:belief_t` to the as-of date; a June restatement (`recorded_at=June > :belief_t`) is filtered → original returned, **no leakage**.

### Multi-hop with temporal predicate
```sql
WITH RECURSIVE walk AS (
  SELECT a.fund_id, a.fund_id AS root, 0 AS hop FROM fund_aliases a
  WHERE a.alias = :name AND a.recorded_at <= :belief_t
  UNION ALL
  SELECT e.dst_fund_id, w.root, w.hop+1 FROM walk w
  JOIN fund_edge e ON e.src_fund_id = w.fund_id
   AND e.valid_period @> :world_t AND e.recorded_at <= :belief_t
   AND (e.superseded_at IS NULL OR e.superseded_at > :belief_t)
  WHERE w.hop < 4
) CYCLE fund_id SET is_cycle USING path             -- PG14+ cycle guard
SELECT * FROM walk;
```
The traversed `path` (each edge has `provenance_id`) = the citation trail.

### Three options
| Approach | Best for | Verdict |
|---|---|---|
| **Recursive CTE** (core PG) | shallow 2–4-hop over relational edges; ~40× faster than AGE at 2–3 hops | **Primary** — questions are shallow, stays in guarded-SQL surface with provenance |
| **pgvector** (already) | "find the passage about X"; seed/disambiguate names → fund_ids (HippoRAG-style) | **Complement** |
| **Apache AGE** (Cypher-on-PG) | deep/variable-length patterns, graph algos | **Skip initially** — slower on shallow hops, extra operational surface |

Restatement = supersession in 3 statements (close old transaction-time, insert corrected same-valid-time/new-transaction-time); `WHERE superseded_by IS NOT NULL` = a complete restatement audit log. LLM extraction earns its keep only over *unstructured* provenance docs (mine edges → write back into the bi-temporal `fund_edge` table with provenance).

## 5. The finance differentiator
The 2025–2026 frontier converged on temporal-graph memory (Zep shipped; HippoRAG 2 ICML; **TG-RAG on earnings calls w/ HSBC**; **Look-Ahead-Bench** makes point-in-time a *measured safety property*; FinReflectKG (ICAIF'25, 2508.17906) = agentic financial KG with provenance to source filings). Why "point-in-time auditable memory" is novel + valuable: (1) it's a measured safety property, not a feature; (2) compliance/defensibility ("what did we know when we decided, and our source?" = one query over the supersession chain + provenance); (3) no-look-ahead by construction; (4) restatement trails as a product surface (flag funds whose terms/returns were restated after a decision); (5) fail-closed fit (fail-closed on *time* as well as source). **Most stacks expose at most valid-time; transaction-time as-of is the wedge.**

**Positioning:** the frontier proves temporal-graph memory works and finance needs it; our contribution is making it **Postgres-native, per-claim-provenanced, and fail-closed on both time axes** — an allocator memory that can prove what it knew, when, and from where, and is structurally incapable of look-ahead.
