# Sequences — ingestion pipeline & ask + memory

> Derived from `backend/app/features/pipeline/service.py` (ingestion), `backend/app/features/ask/service.py` and `backend/app/features/memory/{service,tasks}.py` (ask + memory), with the enqueue glue from `pipeline/tasks.py` and `ingestion/service.py`, read on 2026-06-12. Stage names, span names and method names match the code.

## Ingestion pipeline

A document arrives via upload or a Drive poll; `IngestionService` writes the `documents` row at `status='downloaded'` and enqueues `process_document`. The worker runs `PipelineService.process_document`, which opens one transaction, starts a `pipeline` trace, and runs the stages below. Every stage emits a `pipeline_event` and a `span`; every LLM call is recorded as an `llm_call`. Verification is deterministic and **fail-closed**: anything that can't be proved against the source text is flagged and routed to `review_items`.

```mermaid
sequenceDiagram
    autonumber
    actor Source as Upload / Drive poll
    participant Ing as IngestionService
    participant Q as Procrastinate queue (Postgres)
    participant Pipe as PipelineService.process_document
    participant LLM as LLMClient (OpenAI)
    participant DB as Postgres

    Source->>Ing: upload() / sync_once()
    Ing->>DB: INSERT document (status=downloaded) + pipeline_event
    Ing->>Q: enqueue_document(document_id)
    Q-->>Pipe: process_document(document_id) [LISTEN/NOTIFY]

    Pipe->>DB: start_trace(kind=pipeline)
    rect rgb(238,244,238)
        note over Pipe,DB: span chunk_embed
        Pipe->>LLM: embed(chunk texts) [batch, non-fatal]
        Pipe->>DB: INSERT doc_chunks (+ embeddings)
    end
    alt PDF with empty text layer
        Pipe->>DB: status=needs_ocr, finish_trace(ok)
    end

    rect rgb(238,244,238)
        note over Pipe,DB: span classify
        Pipe->>LLM: extract_structured(ClassifyResult)
        Pipe->>DB: record llm_call + pipeline_event
    end
    alt doc_type != factsheet
        Pipe->>DB: status=ready (searchable via chunks), finish_trace(ok)
    end

    rect rgb(238,244,238)
        note over Pipe,LLM: span extract (identity ∥ stats ∥ N grid votes)
        Pipe->>LLM: extract_structured(FundIdentity, ReportedStats, ReturnsGrid×grid_votes)
        Pipe->>DB: record one llm_call per call
    end

    Pipe->>Pipe: _merge_grid (majority vote per cell + YTD)
    Pipe->>Pipe: _verify_cells / _verify_facts
    note right of Pipe: quote_in_text · value_matches_quote ·<br/>sane_monthly_return · YTD ∏(1+mᵢ)−1<br/>→ verified | flagged | mismatch

    rect rgb(238,244,238)
        note over Pipe,DB: span resolve (entity resolution)
        Pipe->>DB: alias lookup / best_candidates (fuzzy)
        opt gray-zone match
            Pipe->>LLM: extract_structured(ErSelection)
        end
        Pipe->>DB: upsert fund / share_class / alias
    end
    alt missing fund name
        Pipe->>DB: status=needs_review + review_item, finish_trace(ok)
    end

    Pipe->>DB: _persist monthly_returns (append+supersede) + fund_facts
    Pipe->>DB: review_item per flagged/mismatch field
    alt flagged > 0 OR uncertain merge
        Pipe->>DB: status=needs_review
    else
        Pipe->>DB: status=ready
    end
    Pipe->>DB: finish_trace(ok)
```

Failure handling (not drawn): any exception is caught, the document is set `status=error`, a failed `pipeline_event` is written and the trace is closed `error` — within the same transaction so the partial trace commits; a poisoned transaction falls back to a fresh one (`_record_failure`). A per-document budget meter trips to `needs_review` if cost exceeds `doc_budget_usd`.

## Ask + memory

A question runs `AskService.answer` in one session. It builds a schema prompt from the **live** DB, recalls standing context (a `memory_recall` span over the conversation + user scopes), then runs a bounded tool-calling loop where each generated SQL is guarded and executed under the read-only role. After grounding the answer to concrete row ids and committing, an **answered** turn enqueues `extract_memories`; the worker distills durable facts and consolidates them (ADD / NOOP / SUPERSEDE, or fail-closed to a review item).

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Ask as AskService.answer
    participant Mem as MemoryService
    participant LLM as LLMClient (OpenAI)
    participant DB as Postgres
    participant Q as Procrastinate queue
    participant W as Worker (extract_memories)

    User->>Ask: question, conversation_id?
    Ask->>DB: start_trace(kind=ask) + INSERT user Message
    Ask->>DB: build_schema_prompt (live strategies / fact keys / counts)

    rect rgb(238,244,238)
        note over Ask,Mem: span memory_recall
        Ask->>Mem: recall(scopes=[conversation, user], query_text)
        Mem->>LLM: embed(question)
        Mem->>DB: top-k LIVE in-scope by hybrid score
        Mem->>DB: reinforce strength/access_count/last_accessed
        Mem-->>Ask: recalled memories (count)
    end
    note right of Ask: standing-context block appended<br/>AFTER schema prompt (only if non-empty)<br/>→ static prefix stays cache-friendly

    loop ≤6 turns, ≤2 SQL-error retries
        rect rgb(238,244,238)
            note over Ask,LLM: span ask_turn
            Ask->>LLM: tool_turn(system, input_items, [run_query])
            Ask->>DB: record llm_call
        end
        alt model emits final text
            Note over Ask: break — answer ready
        else model calls run_query(sql)
            Ask->>Ask: validate_sql (sqlguard: single SELECT, allowlist, LIMIT clamp)
            Ask->>DB: run SQL under statement_timeout 5s + SET LOCAL ROLE docintel_readonly
            Ask->>Ask: grounding = (table, row ids) if id column selected
            Ask-->>LLM: rows fed back as function_call_output
        end
    end

    Ask->>DB: INSERT assistant Message
    Ask->>DB: _record_grounding → MessageClaims (grounded | unverified)
    Ask->>DB: finish_trace + COMMIT
    note right of Ask: answered gate = produced a real final answer<br/>(not the canned "couldn't answer reliably" fallback)

    alt answered
        Ask->>Q: enqueue_extract_memories(conversation_id, turn_text, source_message_id)
    end
    Ask-->>User: AskAnswer (text, sql_runs, trace_id)

    Q-->>W: extract_memories(...) [off the request thread]
    W->>Mem: extract(turn_text)
    Mem->>LLM: extract_structured(MemoryExtraction) [durable facts only]
    W->>Mem: remember(scope=conversation, facts)
    loop per fact (dedup_key normalized)
        alt empty key
            Mem->>Mem: SKIP (not written)
        else 0 live matches
            Mem->>DB: ADD live Memory (embedded)
        else 1 match, same text
            Mem->>DB: NOOP (strength += 1)
        else 1 match, different text
            Mem->>DB: SUPERSEDE (retire old valid_to=now, insert new)
        else >1 live match
            Mem->>DB: fail-closed → ReviewItem (kind=merge, ref_table=memories)
        end
    end
```

Both memory seams are **fail-soft** (read-side enrichment, not the fail-closed write path): a recall failure logs and the answer proceeds with no memory block; an enqueue failure logs and the already-committed answer still returns. The supersede UPDATE carries `valid_to IS NULL` as a liveness gate — a concurrent correction that retired the row makes it match 0 rows, which routes to a `concurrent_supersede_conflict` review item instead of silently overwriting the human's correction.
