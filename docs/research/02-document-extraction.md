# LLM Document Extraction — State of the Art (June 2026)

> **Why this matters:** Option A's core challenge is extracting structured data from heterogeneous financial documents *without per-document parsers*. This research settles the big architectural questions: send PDFs straight to Claude vs preprocess, how to design extraction schemas that don't collapse, how to get per-field provenance and confidence, and how to evaluate accuracy credibly. Researched June 2026; claims marked "(unverified)" come from background knowledge.

## Key Takeaways

- At low document volume, **sending PDFs directly to a frontier VLM is the defensible default**: Claude's native PDF support converts each page to an image plus extracted text (~1,500–3,000 text tokens/page + image tokens, ~7,000 tokens for a 3-page PDF in full visual mode), with limits of 32 MB / 100–600 pages per request. Preprocessing pipelines win on cost/latency at scale, not on accuracy for messy financial tables.
- **Do NOT use one giant extraction schema.** ExtractBench (KDD 2026) found output volume is the dominant failure predictor: all frontier models produced 0% valid output on a 369-field SEC 10-K schema. Decompose into small per-section calls (fund metadata, returns table, fees) and merge.
- **Valid JSON ≠ correct extraction**: ExtractBench saw 90% schema-valid JSON but only 12.5% field-level pass rate on one domain. Eval values, not just structure.
- For per-field provenance, Claude's Citations API returns guaranteed-verbatim quotes with 1-indexed page numbers — **but it is API-incompatible with structured outputs (400 error)**. Practical pattern: prompt for JSON with `{value, source_quote, page}` per field, then programmatically verify the quote appears in the document text (deterministic anti-hallucination check).
- For confidence: **self-consistency (sample N extractions, measure agreement) plus quote-verification beats self-reported confidence**; logprobs are the most accurate single signal where exposed (OpenAI exposes them; Anthropic does not — unverified).
- **Make every schema field nullable** and distinguish "explicitly absent" from "missing/uncertain" (three-state handling) to separate omission from hallucination.
- If preprocessing is needed (huge PDFs, cost control), **Docling** (IBM, open-source) is the strongest open option for financial tables (97.9% complex-table cell accuracy in a 2025 benchmark); LlamaParse is fastest (~6s/doc); Reducto is the commercial reference for financial/legal docs.
- Evaluate with a small golden dataset and **type-aware per-field comparators**: exact match for identifiers, numeric tolerance for returns/AUM, fuzzy match for names, LLM-judge only for free text.

## Findings

### 1. Direct-to-LLM extraction vs OCR/parsing pipelines

The 2025–2026 consensus is workload-dependent routing rather than one answer. Claude's official docs describe native PDF processing as dual-channel: each page is converted to an image AND its text is extracted, both given to the model — which is why frontier VLMs handle charts, multi-column layouts, and borderless tables that text-only extraction mangles. Costs are concrete: 1,500–3,000 text tokens/page plus image tokens; full visual mode uses ~7,000 tokens for a 3-page PDF vs ~1,000 for text-extraction-only mode. Limits: 32 MB/request, 600 pages (100 for 200k-context models); recommended practices include placing PDFs before text in the message, splitting large docs, prompt caching, and the Batch API for volume.

Practitioner comparisons (TableFlow, Parsli, Modal) converge on: for clean born-digital PDFs, traditional extraction is accurate enough and far cheaper; for degraded scans, VLMs win by ~10–15 percentage points because they use visual context, not pixel-level recognition. A hybrid pattern — cheap OCR/text-layer extraction for ~80% of docs, VLM fallback for failures — gives near-LLM accuracy at near-OCR cost.

The Hybrid OCR-LLM paper (arXiv 2510.10138, Oct 2025) tested 25 method combinations on enterprise documents: deterministic table-parsing pipelines hit F1≈1.0 at sub-second latency on structured formats, while direct multimodal extraction matched accuracy (F1=0.999) but took 33.9s — a 54× speed gap. Their recommendation: format-aware routing with multimodal as fallback. **At ~20 messy documents, direct-to-VLM is simpler, more robust to layout variety, and the cost difference is irrelevant at that scale.**

### 2. Document parsing tools landscape

The Procycons benchmark (Mar 2025; corporate reports with 54 tables) is the most quantitative head-to-head: **Docling** achieved 97.9% cell accuracy on complex tables (best for structural fidelity); **Unstructured** got 100% on simple tables but 75% on complex structures with column-shift errors; **LlamaParse** was numerically strong but misplaced values structurally. Speed inverted: LlamaParse ~6s regardless of size; Docling 6–65s; Unstructured 51–141s.

The Firecrawl roundup (Apr 2026) confirms the current landscape: Docling (IBM, ~61k GitHub stars, actively maintained) excels on complex PDFs with LangChain/RAG integration but downloads 1–2 GB of model weights; Marker runs a multi-stage pipeline of small specialized models producing "layout-perfect Markdown," best fully-local option, wants a GPU; LlamaParse (cloud) is fast but interleaves adjacent-column text on hard layouts; Unstructured is cloud-API-centric with per-job limits; Reducto (commercial, no self-host) combines VLMs with "agentic OCR correction" and is positioned as strongest for financial/legal documents — Extend and Tensorlake occupy the same commercial niche (unverified).

pymupdf/pdfplumber (unverified): both are mature, fast, non-ML text-layer extractors — pdfplumber's rule-based table detection works on ruled, born-digital tables but fails on borderless financial layouts; PyMuPDF is the standard cheap text/markdown dump (pymupdf4llm) to feed an LLM.

### 3. Key research papers

The authoritative recent synthesis is "A Survey on MLLM-based Visually Rich Document Understanding" (arXiv 2507.09861, v2 Apr 2026). It documents the field's shift from specialized pretrained models to general multimodal LLMs. Pre-LLM foundations: LayoutLM extended BERT with 2D position embeddings; LayoutLMv2 unified text+layout+vision in one transformer; LayoutLMv3 dropped the CNN for a pure-transformer vision encoder. Donut pioneered OCR-free end-to-end document understanding generating structured output directly from pixels. Table Transformer with PubTables-1M remains the standard table-structure-recognition baseline (unverified).

Benchmarks per the survey — KIE: SROIE, FUNSD, DocILE, Form-NLU, KVP10k; VQA: DocVQA, DUDE, MTVQA; multi-page: MMLongBench-Doc, LongDocURL. CORD (receipt KIE, used by Donut) is the other classic KIE benchmark (unverified).

Notable 2025–2026 LLM-extraction work: **PARSE** (arXiv 2510.08623) treats JSON schemas as contracts and shows LLMs degrade on complex nested schemas, motivating schema optimization; **SO-Bench** (arXiv 2511.21750) benchmarks multimodal LLMs on structured output over realistic nested schemas; **LLMStructBench** (arXiv 2602.14743, Feb 2026) finds SOTA models often fail to produce schema-compliant AND semantically faithful JSON; **DocETL** (arXiv 2410.12189) introduces agentic query rewriting for complex document-processing pipelines. Survey-identified open challenges directly relevant here: hallucination/grounding, multi-page dependency modeling, and OCR cascade errors.

### 4. Best practices for structured extraction with LLMs

**Schema design.** ExtractBench's central finding: output volume, not input length, predicts failure — decompose large schemas into multiple focused extraction calls. PARSE shows nested-entity schemas are a specific weak point. Use three-state field semantics (value present / explicitly null / missing) so absence in the document is distinguishable from extraction failure — make every field nullable rather than forcing the model to invent values.

**Constrained outputs.** JSON-schema-constrained decoding guarantees parseability but not correctness — LLMStructBench and ExtractBench both show valid JSON with wrong values is the common failure mode.

**Provenance.** Claude's Citations API chunks documents into sentences and returns typed citations: `page_location` (1-indexed start, exclusive end) for PDFs, `char_location` for text, with `cited_text` guaranteed verbatim ("deterministic quoting" per Simon Willison) and not counted as output tokens. Critical constraint: **citations are incompatible with structured outputs (API returns 400)**, and scanned PDFs without a text layer aren't citable. So for per-field provenance in JSON, the practical pattern is prompt-based: require `{value, page, source_quote}` per field and verify each quote against extracted page text programmatically — a deterministic hallucination check.

**Confidence.** Three signal families: logprobs (most accurate single signal where available), self-consistency (sample N times, measure agreement — BSDetector, arXiv 2308.16175, combines "observed consistency" with "self-reflection certainty"), and self-reported confidence (weakest alone; poorly calibrated per arXiv 2601.08134). A pragmatic per-field confidence = quote-verification pass/fail + cross-sample agreement, optionally letting the model emit a calibrated label (high/medium/low) as a tiebreaker.

### 5. Evaluating extraction accuracy

**ExtractBench** (arXiv 2602.12247, Feb 2026, ACM SIGKDD) is the most rigorous current methodology and worth copying at small scale: 35 PDFs across five domains (incl. SEC filings), 12,867 human-annotated gold fields. Its scoring principles: (1) **type-aware per-field comparators** — exact match for identifiers, numeric tolerance for quantities, Levenshtein fuzzy match for names, LLM-judged semantic equivalence only for free text; (2) **three-state handling** separating omission from hallucination; (3) LLM-based alignment of object arrays before scoring (so a reordered returns table isn't scored as all-wrong); (4) recursive evaluation of nested structures. Headline result — 4.6% aggregate field pass rate across six frontier models on hard schemas — is a warning that financial extraction needs decomposition and review loops, not single-shot trust.

Practitioner guidance (Relari and similar) converges on: build a small, curated golden dataset early (even 10–20 documents); compute field-level precision/recall/F1 rather than document-level accuracy; accept that no single global metric works. Production teams combine automated per-field scoring against the golden set with human review of sampled records, plus monitoring of schema-validity rate, null/abstention rate, and quote-verification failure rate (unverified). **A tiny golden set with type-aware field scorers and a confusion report (correct / wrong / hallucinated / omitted per field) is the highest-credibility deliverable.**

## Sources

- [PDF support — Claude API Docs](https://platform.claude.com/docs/en/build-with-claude/pdf-support) — official mechanics of native PDF ingestion (page image + text dual-channel), token costs, 32 MB/600-page limits.
- [Citations — Claude API Docs](https://platform.claude.com/docs/en/build-with-claude/citations) — citation types (`page_location` for PDFs), sentence chunking, verbatim `cited_text`, hard incompatibility with structured outputs.
- [Anthropic's new Citations API — Simon Willison](https://simonwillison.net/2025/Jan/24/anthropics-new-citations-api/) — independent analysis of "deterministic quoting" vs prompt-engineered citations.
- [ExtractBench](https://arxiv.org/html/2602.12247v2) (Feb 2026, ACM SIGKDD) — PDF-to-JSON benchmark incl. SEC filings; type-aware field metrics, three-state null handling; frontier models fail on giant schemas. The eval blueprint.
- [A Survey on MLLM-based Visually Rich Document Understanding](https://arxiv.org/html/2507.09861v2) (v2 Apr 2026) — map of model families (LayoutLM lineage, Donut), KIE/VQA benchmarks, open challenges.
- [Hybrid OCR-LLM Framework for Enterprise-Scale Document Information Extraction](https://arxiv.org/html/2510.10138v1) (Oct 2025) — 25 pipeline configurations; deterministic parsing matches multimodal accuracy at 54× speed; format-aware routing.
- [PDF Data Extraction Benchmark 2025 — Procycons](https://procycons.com/en/blogs/pdf-data-extraction-benchmark/) — Docling vs Unstructured vs LlamaParse quantitative results.
- [Best PDF Parsers for AI and RAG Workflows in 2026 — Firecrawl](https://www.firecrawl.dev/blog/best-pdf-parsers) — current maintenance status of Docling, Marker, LlamaParse, Unstructured, Reducto.
- [PARSE: LLM Driven Schema Optimization](https://arxiv.org/html/2510.08623v1) (Oct 2025) — schemas as contracts; degradation on nested schemas.
- [SO-Bench](https://arxiv.org/html/2511.21750v1) (Nov 2025) — structured-output benchmark for multimodal LLMs.
- [LLMStructBench](https://arxiv.org/pdf/2602.14743) (Feb 2026) — SOTA models fail joint schema-compliance + semantic fidelity.
- [DocETL](https://arxiv.org/pdf/2410.12189) — agentic decomposition/rewriting for document pipelines.
- [BSDetector — Quantifying Uncertainty in LLM Answers](https://arxiv.org/pdf/2308.16175) — confidence = observed consistency + self-reflection certainty.
- [How Reliable are Confidence Estimators for LRMs?](https://arxiv.org/pdf/2601.08134) (Jan 2026) — benchmark of confidence estimators in high-stakes domains.
- [OCR vs LLMs in 2025 — TableFlow](https://tableflow.com/blog/ocr-vs-llms) / [LLM-Based OCR vs Traditional — Parsli](https://parsli.co/blog/llm-ocr-vs-traditional-ocr) — practitioner cost/accuracy tradeoffs.
- [Golden Dataset for LLM pipeline evaluation — Relari](https://medium.com/relari/how-important-is-a-golden-dataset-for-llm-pipeline-evaluation-4ef6deb14dc5) — golden-dataset practice.
- [Reducto parser comparison](https://llms.reducto.ai/document-parser-comparison) (vendor-authored) / [Docling vs Marker vs LlamaParse — CodeCut](https://codecut.ai/docling-vs-marker-vs-llamaparse/) — additional 2025 comparisons.
