# Diagrams

Five views of the system — four rendered as Mermaid, plus the folder structure as a text tree — each kept diffable alongside the code. They answer different questions:

- **[System](system.md)** — *What runs, and what talks to what?* The four containers (web, api, worker, db), their ports and env vars, the OpenAI and Google Drive seams, and the `entrypoint.sh` boot sequence. Start here for deployment and the request/queue topology.
- **[ERD (current schema)](erd.md)** — *What does the database hold?* Every table the ORM declares, with primary/foreign keys and the most semantic columns, plus the hypertables, partial-unique indexes (the append + supersede invariant) and the least-privilege read role.
- **[Classes (ORM & services)](classes.md)** — *How is the code wired?* The ORM mixin/inheritance shape (timestamps, provenance) and the DI container feeding each feature service its constructor dependencies and key public methods.
- **[Sequences (pipeline & ask)](sequences.md)** — *How does a document get extracted, and how is a question answered?* Two end-to-end flows with the real stage, span and method names — including the fail-closed verification path and the fail-soft memory seams.
- **[Folder structure](folder-structure.md)** — *Where does code live?* An annotated tree of the repo with a one-line responsibility per package, and the one enforced import rule that keeps domain logic free of I/O.

## Accuracy rule

Every diagram on these pages is **derived from the current code on 2026-06-12** — read straight from `app/adapters/orm.py`, `app/core/container.py`, `app/api.py`, `docker-compose.yml`, `entrypoint.sh`, and the feature services — not from the design-time docs. The historical [design-time ERD](../architecture/option-a-erd.md) predates the `memories` table and the Memo-Builder tables and is kept only for provenance; where the two disagree, **these pages are authoritative**.

When the schema, the container providers, or a service's public surface changes, regenerate the affected diagram from the source rather than editing it by hand. To stay legible the ERD and class diagrams deliberately elide some columns/classes (noted on each page); the source files remain the exhaustive reference.
