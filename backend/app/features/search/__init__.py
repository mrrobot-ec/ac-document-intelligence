"""Global search: Postgres ILIKE/FTS over funds, aliases, documents, chunks.

Single GET endpoint returning fund / document / chunk hits — the cheap, expected
browse affordance that sits alongside filters and the Ask agent.
"""
from __future__ import annotations
