# Memory Research Brief 1 — Taxonomy & Cognitive Architectures for Language Agents

> Facet 1 of 5 (agent-memory research, 2026). The conceptual frameworks: what kinds of memory exist, the read/write/manage/forget operations, and how a SOTA agent wires them into its loop. See `docs/architecture/agent-memory-design.md` for the consolidated design.

## 1. Papers table (foundational → cutting-edge)

| # | Title · Venue · Year | Core contribution | Key result / framing | Link |
|---|---|---|---|---|
| 1 | **CoALA: Cognitive Architectures for Language Agents** · TMLR 2023 (v3 2024) | The canonical taxonomy: working + long-term (**episodic / semantic / procedural**); structured action space + propose→evaluate→select loop. | Conceptual framework — the north-star vocabulary. | https://arxiv.org/abs/2309.02427 |
| 2 | **Generative Agents** · UIST'23 | Memory stream + retrieval scoring (**recency · importance · relevance**) + **reflection** that cites its source records. | `score = α_rec·recency + α_imp·importance + α_rel·relevance` (all α=1, min-max normalized); recency exp-decay 0.995; importance LLM-rated 1–10; reflections fire when summed importance > 150 and cite source observations. | https://arxiv.org/abs/2304.03442 |
| 3 | **MemGPT: LLMs as Operating Systems** · 2023 | Virtual context management — OS-style paging between main context / recall / archival storage; LLM self-manages via function calls. | The "LLM-as-OS / memory hierarchy" framing nearly all 2025–26 systems inherit. | https://arxiv.org/abs/2310.08560 |
| 4 | **A Survey on the Memory Mechanism of LLM-based Agents** · 2024 | Organizes memory sources/forms/operations + the **read/write/manage** loop; memory as the substrate of self-evolution. | Establishes the operations vocabulary the field now uses. | https://arxiv.org/abs/2404.13501 |
| 5 | **Episodic Memory is the Missing Piece for Long-Term LLM Agents** · 2025 | Defines episodic memory via 5 properties: long-term storage, explicit reasoning over memory, single-shot learning, instance-specific detail, contextual binding (who/when/where/why). | Best articulation of why episodic ≠ semantic. | https://arxiv.org/abs/2502.06975 |
| 6 | **A-MEM: Agentic Memory** · 2025 | Zettelkasten self-organizing memory: structured notes {context, keywords, tags} that dynamically link + update prior notes. | Outperforms baselines across 6 models; memory as an evolving network. | https://arxiv.org/abs/2502.12110 |
| 7 | **Mem0** · ECAI 2025 | Production extract→consolidate→retrieve; optional graph memory. | LOCOMO +26% over OpenAI memory; **91% lower p95 latency, >90% token savings** vs full-context. | https://arxiv.org/abs/2504.19413 |
| 8 | **MIRIX: Multi-Agent Memory** · 2025 | Extends CoALA's 4 types to 6: Core, Episodic, Semantic, Procedural, **Resource**, **Knowledge Vault**; multimodal. | **85.4% LOCOMO** (SOTA at pub); the taxonomy is extensible beyond CoALA's four. | https://arxiv.org/abs/2507.07957 |
| 9 | **MemOS / Mem-Cube** · 2025 | Memory as a first-class OS resource across **parametric / activation / plaintext** substrates; standardized lifecycle + governance + transitions. | Strongest 2025 governance/lifecycle framing; controlled promotion plaintext→activation→parametric. | https://arxiv.org/abs/2507.03724 |
| 10 | **SSGM: Governing Evolving Memory** · Mar 2026 | Governance middleware decoupling cognition from memory: validates writes, filters reads, reconciles vs an immutable log; corruption taxonomy (stability/validity/efficiency/safety). | Write-gate truth-maintenance, cryptographic provenance on reads, dual-track storage (mutable graph + append-only ledger) with rollback. | https://arxiv.org/abs/2603.11768 |
| 11 | **MemMachine: Ground-Truth-Preserving Memory** · Apr 2026 | Layered (Observation→Episodic→Semantic→Procedural) where every consolidated memory retains traceable links to source observations; corrections propagate upward. | Literally states the "auditable memory" pitch — provenance from derived memory to raw data, audit trails, hallucination-free consolidation. | https://arxiv.org/abs/2604.04853 |
| 12 | **Memory for Autonomous LLM Agents (survey)** · Mar 2026 | 3-D taxonomy: temporal scope × representational substrate × control policy; formalizes write–manage–read + implicit forgetting. | Benchmark reality check: near-perfect LOCOMO → 40–60% on MemoryArena. Best 2026 "state of the field" citation. | https://arxiv.org/abs/2603.07670 |

Adjacent: The Rise and Potential of LLM-Based Agents (2309.07864); G-Memory (NeurIPS 2025, 2506.07398); HaluMem (2511.03506).

## 2. The synthesized taxonomy

**Four core types (CoALA, cognitively grounded):**
- **Working** — active info for the *current decision cycle* (the in-context scratchpad). Root: Atkinson–Shiffrin / Baddeley.
- **Episodic** — experience from earlier cycles: timestamped events, trajectories, past Q&A + outcomes. Root: Tulving episodic (instance-specific, contextually bound).
- **Semantic** — de-contextualized knowledge/facts (external or inferred). Root: Tulving semantic.
- **Procedural** — skills/how-to, *implicit* (weights) + *explicit* (agent code: action implementations + decision procedures).

**Newer layers (MIRIX/MemOS):** Core memory (always-in-context persona/constraints), Resource/Knowledge-Vault (large artifacts + sensitive structured secrets), and a **substrate axis** orthogonal to type (plaintext / vector / structured / executable / activation / parametric).

**The operations loop — WRITE → MANAGE → READ (+ FORGET):**
- WRITE: store, dedup, importance-score, resolve contradictions.
- MANAGE: summarize, compress, consolidate (episodic→semantic), update/re-link.
- READ: retrieve by need — recency×importance×relevance, graph traversal, or causal/goal-directed.
- FORGET: implicit decay / budget-aware deletion preserving coherence.

**Wiring into the loop (CoALA cycle):** Observe (write working + append episodic) → Plan (retrieve episodic+semantic+procedural into working, reason, score/select) → Act (tools/answer, feedback to working) → Learn (persist episodic, abstract to semantic with source-citing reflection, update procedural, dedup/resolve, apply forgetting).

## 3. Mapping to the Ask agent over fund data

| Type | Holds in this product | Read | Write/Manage/Forget |
|---|---|---|---|
| Working | current Q, resolved fund ids, rows returned this turn, draft answer + claims | into the answer prompt | discarded; durable residue → episodic |
| Episodic | past Q→SQL→rows→answer→claims→trace + accept/correct/flag signal (≈ existing `messages`+`message_claims`+`traces`) | prime current plan; recall prior corrections | append-only ledger (audit); summarize long convos; no forget on the ledger |
| Semantic | allocator mandate, watchlist, entity-prefs ("the macro fund"=#42), learned fund facts — **provenance-stamped** | ground entity resolution; bias to watchlist; interpret terms | write via reflection; contradiction-resolution critical; supersede stale, keep history |
| Procedural | vetted SQL templates, join paths, guardrail patterns, NL-intent→query-shape | retrieve a vetted template vs generate from scratch | write on verified success; version; deprecate on guard-fail/migration |
| Resource/Vault | source docs (provenance targets); sensitive structured LP terms | linked from claims | access-scoped per user |

Cheapest high-value wins: **semantic + procedural** (both cut errors + tokens, both fit provenance). Episodic largely already persisted — work is retrievability + outcome-labeling.

## 4. The "auditable memory" angle — academic precedent (2026)
- **MemMachine (2604.04853)** — derived memories retain links to source observations; corrections propagate upward; audit trails; consolidation grounded in verified observations (no hallucinated memory). Closest published system to "auditable memory."
- **SSGM (2603.11768)** — write-gate (TMS rejects contradictions of protected core facts), read-gate (cryptographic provenance + freshness), dual-track (mutable graph + append-only ledger) with replay/rollback. "Fail-closed verification, applied to memory."
- **Generative Agents (2304.03442)** — reflections store pointers to supporting observation records ("cite the particular records"). Provenance-tracked memory has been in the canon since 2023.

Du-2026 lists "provenance-aware retrieval" and "trustworthy reflection" as emerging frontiers; HaluMem benchmarks hallucinations *in the memory system itself*.

**Design pattern:** (1) every semantic/procedural entry carries a `provenance` field → the episodic ledger → the `message_claims`→source-row chain we already have; (2) two-track store (append-only episodic ledger = ground truth; mutable derived semantic/procedural always linked back); (3) fail-closed write-gate (verify against cited source + existing entries; if ungroundable, don't store); (4) inspect/correct UI (every entry provenance-stamped → click-to-source + edit/retract with upward propagation).

## 5. Cutting-edge 2025–2026
- Memory as OS resource with substrate axis (MemOS) — type × storage, with controlled promotion. Stay plaintext/structured (auditing requires it).
- **Governance/correctness of evolving memory** (SSGM, MemMachine, HaluMem — all 2026): from "can it remember?" to "is it correct, fresh, non-poisoned, auditable over time?" This is our lane.
- The evaluation reckoning (Du-2026; MemoryArena): LOCOMO-saturating systems collapse to 40–60% on decision-relevant tasks. Optimize for "memory that changes the answer correctly."
- Beyond similarity retrieval: causally-grounded + goal-directed reads.
- Self-organizing/hierarchical memory (A-MEM links, G-Memory tiers, MIRIX 6-type).
- Principled consolidation & "learning to forget" (hippocampal replay, reconsolidation, spaced repetition, budget-aware deletion).

**Bottom line:** adopt CoALA's 4-type vocabulary; reads via recency×importance×relevance (or goal-directed for SQL intents); lean into the 2026 governance frontier (MemMachine + SSGM) — the academic articulation of our provenance + fail-closed thesis. Ship semantic + procedural first.
