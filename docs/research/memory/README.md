# Agent-Memory Research (2026)

Five parallel literature surveys (papers prioritized 2024–2026) behind the **auditable, bi-temporal, self-improving memory** design for the Ask agent. Consolidated design + phased build plan: **[`../../architecture/agent-memory-design.md`](../../architecture/agent-memory-design.md)**.

| # | Brief | Covers |
|---|---|---|
| 1 | [Taxonomy & cognitive architectures](01-memory-taxonomy-cognitive-architectures.md) | CoALA working/episodic/semantic/procedural; read/write/manage/forget; the auditable-memory precedent (MemMachine, SSGM) |
| 2 | [Production memory algorithms](02-production-memory-algorithms.md) | Mem0 ADD/UPDATE/DELETE/NOOP, MemGPT/Letta sleep-time, MemoryBank `R=e^(−t/S)`, A-MEM, Generative-Agents scoring, Zep — **+ a concrete `Memory` table, extraction prompt, retrieval SQL, consolidation job for our stack** |
| 3 | [Temporal/graph memory + finance](03-temporal-graph-memory-finance.md) | HippoRAG(2) PPR, GraphRAG, RAPTOR, Zep bi-temporal, **TG-RAG (HSBC, earnings calls), Look-Ahead-Bench (finance look-ahead)** — + Postgres-native bi-temporal `AS OF` design (no-look-ahead) |
| 4 | [Procedural / self-improving memory](04-procedural-self-improving-memory.md) | Reflexion, ExpeL, Voyager, AWM, AutoGuide + text-to-SQL-from-experience (DAIL-SQL, Continual-T2SQL NeurIPS'25, LPE-SQL) — + `SqlSkill`/`SqlInsight` design (the agent learns from verified successes + review corrections) |
| 5 | [Evaluation, governance, privacy](05-evaluation-governance-privacy.md) | LOCOMO/LongMemEval/MemoryArena/HaluMem/BEAM; AgentPoison/MINJA/MEXTRA + defenses; **machine-unlearning + GDPR Art.16/17 + SEC 17a-4/204-2** erasure design; the memory eval plan |

**The one-line thesis:** extend our PROVENANCE + FAIL-CLOSED VERIFICATION discipline to what the agent *remembers* — memory entries carry provenance to a verified row, append+supersede (never overwrite), are bi-temporal (no look-ahead), fail-closed on write (contradictions → review queue), and are exactly erasable (plaintext Postgres, not weights). This is the 2026 research frontier *and* a finance compliance requirement.

**Build order:** ① semantic memory (mandate/watchlist/entity-prefs) → ② self-improving SQL memory → ③ bi-temporal as-of → ④ governance/privacy. Phase 1 in progress.
