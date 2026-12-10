from __future__ import annotations

import json

from ..context import RunContext
from ..prompts import format_knowledge


def spec_summary(ctx: RunContext) -> str:
    return json.dumps(ctx.spec.model_dump(mode="json", by_alias=False), indent=2)


def knowledge_for(ctx: RunContext, query: str, module_type: str | None = None, top_k: int = 3) -> str:
    return format_knowledge(ctx.search(query, top_k=top_k, module_type=module_type))


def architecture_excerpt(ctx: RunContext, agent_id: str, limit: int = 4000) -> str:
    docs = ctx.read_category(agent_id, "architecture")
    text = next(iter(docs.values()), "")
    return text[:limit] if text else "(architecture not available)"
