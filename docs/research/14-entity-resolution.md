# Fund-Name Entity Resolution (June 2026)

> **Why this matters (Option A, D5):** "Atlas Global Opportunities Fund Ltd — Class A" / "Atlas Global Opps (A)" / "ATLAS GLOBAL OPPORTUNITIES — CL A USD" must merge correctly, and Class A must NOT merge with Class I. This pins the pipeline, the libraries, the thresholds, and the fund/share-class data model.

## Key Takeaways — the pipeline

1. **Extract structure BEFORE matching (highest-leverage step):** regex out the **share-class token** ("Class A"/"Cl A"/"(A)"/"Series A" → `share_class: "A"`) and **currency token** (USD/EUR) into fields; strip **legal suffixes** (Ltd, LP, LLC, Fund, SP, "Segregated Portfolio", PLC, SICAV, ICAV). The residual base name is what you match.
2. **Tier 1 — exact match on a fingerprint key** (OpenRefine recipe): trim → lowercase → strip punctuation → ASCII-fold accents → tokenize → sort → dedupe → rejoin. Collapses case/punctuation/word-order variants; resolved ~60% in the reference production pipeline.
3. **Tier 2 — fuzzy on the residue: `token_set_ratio` (fuzzball) primary, Jaro-Winkler tiebreaker.** Token-based metrics beat character edit-distance for org names (word order, generic tokens); Jaro-Winkler beats Levenshtein on short names. **Thresholds**: auto-merge ≥ ~92 (token_set_ratio 0-100), gray zone ~80–92 → tier 3, reject < 80. (Production reference points: 0.863 Jaro-Winkler auto-cutoff; AML screening uses 0.85–0.90.)
4. **Tier 3 — LLM adjudication of the gray zone, as SELECTION not pairwise.** COLING 2025 evidence: "select the matching record from candidates (or none)" scores **81.6% F1 vs 64.0%** for pairwise yes/no matching — and it's cheaper. Prompt: new row {name, class, currency} + candidate list + "same fund entity, or none? one-line reason." Watch **position bias** — keep candidate lists short/shuffled. Persist decisions to `fund_aliases` so they auto-resolve next time.
5. **Data model: fund (parent) + share class (child)**, mirroring Morningstar (Share Class Id linked under one Fund Id): **return series key on fund + share_class + currency** (Class A ≠ Class I — different fees → different returns, never merge); **terms/strategy/manager attach to the parent fund**. Cayman feeder vs Delaware master = distinct funds, optionally linked.
6. **Skip embeddings.** Our variants are punctuation/abbreviation/order — fingerprint + token-set handles them; short-name embeddings risk over-merging distinct entities and add infra for no gain. Revisit only for genuinely lexically-divergent aliases.
7. **Review UX (OpenRefine pattern):** cluster view with member variants + editable canonical value, "merge cluster" action, an **uncertain-merge queue** ("Is this the same as X? Yes / No / Different share class"), and **unmerge** — confirmed decisions become persisted aliases.

## Library status (June 2026)

| Library | Status | Use |
|---|---|---|
| `fuzzball` | **v2.2.3, Aug 2025, active**, TS types | token_set_ratio / token_sort_ratio / partial — primary |
| `fastest-levenshtein` | active | raw distance primitive if needed |
| `string-similarity` | **DEPRECATED — archived May 2023** | do not use |
| `talisman` | broad NLP metrics (unverified maintenance) | alternative |

## Sources

- [Etingin-Frati — Multi-Stage Company Name Matching](https://etinginfrati.com/company-matching/) (fetched) — the production blueprint: normalization, exact→fuzzy→FTS→IDF waterfall (~60% exact), GPT-4 as gray-zone "registry expert."
- [OpenRefine — Clustering in depth](https://openrefine.org/docs/technical-reference/clustering-in-depth) (fetched) — fingerprint/n-gram/phonetic methods, nearest-neighbor blocking, the cluster-merge UX.
- [Match, Compare, or Select? (COLING 2025, arXiv 2405.16884)](https://arxiv.org/html/2405.16884v3) (fetched) — **selection 81.6% vs matching 64.0% F1**; ComEM 85.6% at ~half cost; position bias.
- [fuzzball](https://github.com/nol13/fuzzball.js) (fetched) — v2.2.3 Aug 2025, active. [string-similarity](https://github.com/aceakash/string-similarity) (fetched) — archived/deprecated.
- [Morningstar — Share Class Id glossary](https://admainnew.morningstar.com/directhelp/Glossary/Operations/Common/Share_Class_Id.htm) (fetched) — share classes linked under one Fund Id; per-class return series.
- [Appaloosa — string similarity compared](https://medium.com/@appaloosastore/string-similarity-algorithms-compared-3f7b4d12f0ff) (fetched) — Jaro-Winkler for short names; 0.863 production threshold; Levenshtein length-sensitivity.
- [Cohen/Ravikumar/Fienberg — String Distance Metrics for Name-Matching (CMU)](https://www.cs.cmu.edu/~wcohen/postscript/ijcai-ws-2003.pdf) — canonical academic reference (hybrid token+char wins; PDF didn't extract, conclusion corroborated by secondaries).
- [Match-Data Studio — fuzzy matching explained](https://match-data.studio/blog/fuzzy-matching-algorithms-explained/) / [IBM matching algorithms](https://www.ibm.com/docs/en/wm-onedata/10.5.0?topic=guide-matching-algorithms-use-cases) — token-based for company names (search-sourced).
- [Flagright](https://www.flagright.com/post/jaro-winkler-vs-levenshtein-) — AML threshold practice (search-sourced).
- Embedding caveats: [Babel Street](https://www.babelstreet.com/blog/word-embeddings-for-fuzzy-matching-of-organization-names), [ING — matching company names at scale](https://medium.com/wbaa/matching-company-names-at-scale-af20429a80c7), [CompanyName2Vec (arXiv 2201.04687)](https://arxiv.org/pdf/2201.04687) — embeddings boost recall on divergent names but must combine with string signals; over-merge risk.
- [OpenCorporates LEI knowledge base](https://knowledge.opencorporates.com/knowledge-base/lei-legal-entity-identifier/) — identifier normalization practice (search-sourced).
