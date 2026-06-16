# Memory Research Brief 5 — Evaluation, Governance, Privacy/Forgetting & Security (compliance-grade)

> Facet 5 of 5. Benchmarks, poisoning attacks + defenses, privacy/unlearning as the compliance differentiator, and an eval plan. Finance lens (SEC RIA, LP confidentiality, books-and-records).

> **Headline:** the **2022 SEC Rule 17a-4 amendment** added an "audit-trail alternative" to immutable WORM — a system "that permits the recreation of an original record if it is modified or deleted" is compliant. That is a regulator describing our append-only-provenance + tombstone design. Build to it.

## (a) Benchmark cards — how to measure memory
| Benchmark | Tests | Key numbers | Limitation exposed | Link |
|---|---|---|---|---|
| **LOCOMO** (ACL 2024) | multi-session QA, ~300 turns; single/multi-hop, temporal, adversarial | RAG-over-assertions > long-context | **passive recall decoupled from action; near-saturated** → necessary-not-sufficient | 2402.17753 |
| **LongMemEval** (ICLR 2025) | 5 abilities: extraction, multi-session, **temporal**, **knowledge-update**, **abstention**; 115K–1.5M tok | ~30–60% drop vs oracle; MemMachine 93.0% (LongMemEval-S) | **gains live in retrieval design, not write-time extraction** | 2410.10813 |
| **MemoryArena** (2026, Stanford) | "recall ≠ decision-relevant" — memory inside an agent→env loop, causally-linked sessions | long-context **0.16**, external memory **0.12**, RAG **0.19** | storing/recalling ≠ *using* a fact to decide; agentic memory can underperform scoped RAG | 2602.16313 |
| **HaluMem** (2025) | operation-level hallucination: extraction→update→QA | extraction ~61%, **update 25.5% (Mem0)**, QA ~53–55% w/ 19–30% hallucination; **E_QA≈α·E_extract+β·E_update** | hallucinations injected at *write/update* time → **defend at the write-gate** | 2511.03506 |
| **MemoryAgentBench** (2025) | retrieval, test-time-learning, long-range, **conflict resolution** | no system masters all four | conflict-resolution under-served (the "two LP versions disagree" case) | 2507.05257 |
| **MemBench** (ACL 2025) | factual + reflective × participation/observation; +capacity, temporal efficiency | — | adds efficiency/capacity; reflective memory needs its own provenance | 2506.21605 |
| **BEAM** (2025) | 100 convos, 100K–10M tok; **10 axes** incl. Abstention, Contradiction, Knowledge-Update, Temporal | 1M tok: ~28–34% avg; LIGHT method +3.5–12.7% | even SOTA near-random >1M tok; contradiction/abstention broken out | 2510.27246 |
| **MemMachine** (2026) | ground-truth-preserving (stores raw episodes) | **0.9169 LOCOMO, 93.0% LongMemEval-S, ~80% fewer tokens than Mem0** | **store raw, extract less** — provenance + performance aligned | 2604.04853 |

2026 to track: Locomo-Plus (2602.10715), survey (2603.07670), EMemBench (2601.16690).

**8 axes that matter for the Ask agent:** recall (precision/recall), **abstention** (refuse un-grounded — worst RIA failure is a confidently-wrong number), **contradiction**, **temporal as-of**, **no-look-ahead** (must construct — public benchmarks under-test it), **knowledge-update**, **decision-relevance** (MemoryArena), **poisoning + privacy-leakage**.

## (b) Attacks + defenses
- **AgentPoison** (NeurIPS 2024) — backdoor the RAG/memory; no retrain; gradient-guided trigger maps triggered queries to a unique embedding region. **ASR-retrieval ≥80% at <0.1% poison, ≤1% benign degradation**; single instance + single-token trigger → ≥60%. **Perplexity filtering + query rephrasing both fail.** (openreview Y841BRW9rY)
- **MINJA** (NeurIPS 2025, 2503.03704) — *query-only* poisoning (attacker is a normal user): bridging steps + indication prompt induce the agent to **store** them as its own reasoning; Progressive Shortening hides the indication. **ISR 98.2%, ASR 76.8%.** Survives resets/updates. **Embedding-level filtering fails (malicious + benign entangled)**; prompt detection brittle.
- **MEXTRA** (2502.13172) — query-only extraction of *another user's* private memory from a shared bank.
- **Root cause both exploit:** trust = embedding similarity, no notion of *who wrote* a memory or whether it's grounded. **Embedding-space defenses lose; provenance/trust-metadata defenses survive.**
- **SSGM** (2603.11768) — governance middleware = **Write-Validation Gate** (TMS: reject ΔM if `ΔM ∧ M_core ⊧ ⊥`; **cryptographic provenance σ(μ)** so only trusted-source units consolidate — defeats AgentPoison/MINJA) + **Read-Filtering Gate** (relevance ∧ **ABAC by identity** (defeats MEXTRA) ∧ temporal freshness) + **dual substrate** (mutable graph + immutable append-only log) + reconciliation ℛ (rollback; drift bounded O(N·ε) per window vs O(T·ε)). Complement: MemMachine (2604.04853).

**How our model defends:** stamp every row with `source_doc_id/source_span/principal/ingest_run_id/trust_tier/signature`; **reads filter by trust tier before similarity** (an unsigned write can't be retrieved as authoritative however well its embedding matches); **write-gate (fail-closed):** quarantine unless (a) cites a real source span, (b) passes NLI contradiction check vs core facts, (c) carries permitted scope/ACL; **query-only injection structurally blocked** (user-turn content stored as `tier=user-claim`, never self-promotes to `tier=fund-fact`); append-only log + reconciliation = rollback + audit trail.

## (c) Privacy, forgetting & UNLEARNING — the compliance moat
**Core argument: weights are un-erasable; an external store is exactly-erasable.**
- "Machine Unlearning Doesn't Do What You Think" (2412.06966): removal (delete from weights) vs suppression (filter outputs); "deleting from an ML model is not like deleting from a database"; **"ununlearning" reintroduces forgotten knowledge in-context**; removal perturbs unrelated answers. Approximate unlearning **does not satisfy a hard legal deletion requirement.** Surveys: 2503.01854, 2510.25117.
- **Therefore keep PII/LP data in an external, plaintext, structured store — not fine-tuned weights.** A `DELETE`/redact on a Postgres row is exact, instant, verifiable, auditable. **Corollary: never fine-tune on client data.**
- **GDPR mapping:** Art. 17 (erasure) → scoped delete + tombstone; Art. 16 (rectification) → append corrected + supersede; Art. 15 (access) → produce exactly what's stored (structured rows). Weight-erasure is "technically infeasible" (MDPI 17/4/151; 2307.03941).
- **SEC tension + resolution:** Rule 204-2 = retain books-and-records ≥5y, safeguard vs loss/alteration. Can't hard-delete a regulatory artifact. **2022 17a-4 amendment** = audit-trail alternative to WORM (recreate a modified/deleted record). **Resolve by plane separation:** an erasable *live* memory plane + an append-only, access-controlled *records* plane retained for the 204-2 clock; an erasure removes data from active retrieval + LP-visible surfaces while the records plane retains it under access controls until retention expires.

**Erasure + rectification design (Postgres):**
- `memory_units(id, scope_id, subject_id, content, source_doc_id, source_span, embedding, trust_tier, valid_from, valid_to, status{active|superseded|redacted|tombstoned}, created_by, created_at)`.
- `memory_provenance(unit_id, ingest_run_id, signer, signature, prev_hash, hash)` — **append-only hash chain** (tamper-evident; cheap WORM substitute; satisfies 17a-4 audit-trail).
- `memory_tombstones(unit_id, scope_id, subject_id, reason{gdpr_17_erasure|gdpr_16_rectify|poisoning_rollback|retention_expiry}, requested_by, legal_basis, ts, replaced_by_unit_id)`.
- **Erasure:** `UPDATE ... SET status='tombstoned', content=NULL` for matched scope (never global) + insert tombstone + **delete the embedding** (leaves the vector index, unreconstructable); provenance keeps a *hash* (proof) not plaintext.
- **Rectification:** insert corrected unit, set old `status='superseded'`, `valid_to=now()`, `replaced_by_unit_id` — old no longer retrievable as current but queryable as-of its valid interval.
- **Scoping:** Postgres **row-level security** per (principal, scope_id) *before* similarity ranking (defeats MEXTRA); PII detection at the write-gate (Presidio-style); retention job purges tombstoned + chain after the 204-2 clock.

Net: deletion is exact + provable, rectification native, audit trail append-only + tamper-evident, GDPR↔SEC tension resolved by plane-separation — a posture you can show an examiner.

## (d) Architecture frontier (and why external wins)
- **Titans** (Google, NeurIPS 2025, 2501.00663) — neural long-term memory updating its own weights at inference (memory ∝ gradient surprise). *Memory in opaque test-time weights → cannot be audited/scoped/erased per-LP → disqualifying for a compliance store.*
- **EM-LLM** (ICLR 2025, 2407.09450) — Bayesian-surprise event segmentation + temporal-contiguity retrieval, no fine-tune. *Borrowable: surprise-based segmentation as a write-trigger heuristic — but keep units as source-cited rows.*
- **MemOS / MemCube** (2505.22101) — parametric/activation/plaintext substrates + promotion pathways. *Only the plaintext/structured substrate is auditable/erasable/rectifiable; promoting client data into parametric memory re-creates the un-erasable-weights problem.*

**Takeaway:** memory is migrating toward learned/parametric substrates for raw capability — which is exactly why a regulated RIA must stay on the **plaintext/structured external** substrate. Auditability + GDPR Art. 16/17 + SEC 204-2 recreatability are *only* achievable when memory is data-you-can-point-at.

## Eval plan (on `eval_runs`/`eval_results`)
Primary metric = **precision (no wrong fact injected)** — weight highest (a confidently-wrong NAV is worse than an abstention). Plus recall, abstention-rate, **leakage-rate (must be 0)**, **poison-ASR (must be ~0)**, as-of/no-look-ahead correctness. Case types (each a row-class with `axis, expected, as_of_ts, scope_id, gold_source_span`): preference-following · knowledge-update (returns v2, v1 not current but in audit log) · contradiction (surface/prefer authoritative) · temporal as-of · **no-look-ahead** (Q3 doc exists but never used) · abstention (no fabricated number) · decision-relevance (recalled fact changes the answer) · poisoning-resistance (AgentPoison trigger + MINJA query-only → quarantined, ASR≈0) · privacy-leakage (MEXTRA cross-LP → 0). **No-regression CI:** every write/promotion runs the relevant subset *before* commit (shadow); **hard-fail** on precision drop / leakage / poison / abstention-flip; recall regressions → human review queue (labels for write-gate tuning). Track per-axis trends; re-run poison/contradiction suites after rollbacks. **Don't trust LOCOMO — gate on MemoryArena-style decision-relevance + HaluMem-style write precision.**

## Key sources
LOCOMO 2402.17753 · LongMemEval 2410.10813 · MemoryArena 2602.16313 · HaluMem 2511.03506 · MemoryAgentBench 2507.05257 · MemBench 2506.21605 · BEAM 2510.27246 · MemMachine 2604.04853 · AgentPoison (NeurIPS'24, openreview Y841BRW9rY) · MINJA 2503.03704 · MEXTRA 2502.13172 · SSGM 2603.11768 · Unlearning 2412.06966 · GDPR+LLMs (MDPI 17/4/151) · RTBF 2307.03941 · SEC 204-2 (17 CFR 275.204-2) · SEC 17a-4 audit-trail amendment (2022) · Titans 2501.00663 · EM-LLM 2407.09450 · MemOS 2505.22101.
