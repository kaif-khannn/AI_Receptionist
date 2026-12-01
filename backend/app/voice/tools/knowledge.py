"""answer_question: general questions answered only from the owner's approved entries."""

from typing import Any

from pydantic import Field

from app.knowledge.search import search
from app.models import KnowledgeGap
from app.voice.tools.base import ToolArgs, ToolContext, tool

NOT_FOUND_NOTE = (
    "No approved answer. Do not guess or answer from general knowledge. Say you'll check "
    "with the team, and offer request_callback."
)


class Question(ToolArgs):
    question: str = Field(
        min_length=2,
        max_length=300,
        description="The caller's question, in their words "
        "(e.g. 'do I need to be home for the service?').",
    )


@tool(
    "answer_question",
    "Answers to general questions about the company: warranties, guarantees, policies, "
    "payment, cancellations, what to expect on a visit, brands worked on, and similar. "
    "Not for prices, opening hours, coverage or booking: use those tools.",
    Question,
    writes=True,  # logs unanswered questions; idempotent per tool call
)
async def answer_question(ctx: ToolContext, args: Question) -> dict[str, Any]:
    hits = await search(ctx.session, args.question)
    usable = [h for h in hits if h.confident]
    if not usable:
        ctx.session.add(
            KnowledgeGap(
                tenant_id=ctx.tenant_id,
                call_id=ctx.call_id,
                question=args.question[:500],
                best_score=hits[0].score if hits else None,
            )
        )
        return {"found": False, "note": NOT_FOUND_NOTE}
    return {
        "found": True,
        "answers": [{"topic": h.title, "answer": h.content} for h in usable],
        "note": "Answer only from these, briefly and in your own words. Add nothing they "
        "don't say. If none of them actually answers the question, treat it as not found: "
        "say you'll check with the team and offer a callback. Never quote prices from "
        "here: use get_service_price.",
    }
