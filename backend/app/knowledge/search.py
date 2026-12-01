"""Finds the approved knowledge entries that answer a caller's question.

Ranking today is lexical only (decision D14), three signals added together:
- coverage: the share of the question's words (after stemming, stop words removed, trade
  synonyms counted) that appear in the entry. This does most of the work: it is what
  tells "finance on a new boiler" (payment answer) from "boiler brands";
- Postgres full-text rank over title (weight A) and content (weight B), with the
  question's words OR-ed together, because callers rarely use the owner's exact words;
- trigram similarity between the title and the question, which catches typos and
  near-misses ("thermostatic valve" / "thermostat valves").

``search()`` is the only entry point, so meaning-based (vector) search can later be added
as a second signal and fused with this one without changing any caller.

Only ``approved`` entries are ever searched for the AI. The tenant comes from RLS.
"""

import re
import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import KnowledgeCategory

# Below this, a match is too weak to answer from: the AI offers a callback instead.
# Tuned on the demo FAQs (tests/test_knowledge.py): the weakest right answer scored 0.89,
# the strongest wrong one 0.73. Revisit with each client's own test questions.
CONFIDENT = 0.85
# Titles at least this similar to the question are candidates even without shared words.
MIN_TITLE_SIMILARITY = 0.45
COVERAGE_WEIGHT = 1.0
RANK_WEIGHT = 0.5
TITLE_WEIGHT = 0.5

# Trade words callers use for the same thing. Expanding the question (never the stored
# text) keeps entries readable while widening matches.
SYNONYMS: dict[str, str] = {
    "combi": "combination",
    "combination": "combi",
    "rad": "radiator",
    "rads": "radiators",
    "trv": "thermostatic radiator valve",
    "trvs": "thermostatic radiator valves",
    "co": "carbon monoxide",
    "guarantee": "warranty",
    "guaranteed": "warranty",
    "warranty": "guarantee",
    "cert": "certificate",
    "landlord": "landlord gas safety certificate cp12",
    "cp12": "landlord gas safety certificate",
    "pay": "payment",
    "card": "payment",
    "cash": "payment",
    "finance": "payment monthly",
    "cancel": "cancellation",
    "reschedule": "cancellation change appointment",
    "aircon": "air conditioning",
    "ac": "air conditioning",
    "arrive": "arrival time",
    "parking": "park",
}

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

_SQL = text(
    """
    WITH q AS (
        SELECT NULLIF(
            replace(replace(plainto_tsquery('english', :terms)::text, ' & ', ' | '),
                    ' <-> ', ' | '),
            '')::tsquery AS tsq,
            tsvector_to_array(to_tsvector('english', :terms)) AS lexemes,
            greatest(cardinality(tsvector_to_array(to_tsvector('english', :question))), 1)
                AS asked
    )
    SELECT e.id, e.title, e.category, e.content, e.status,
           coalesce(ts_rank_cd(e.search_vector, q.tsq, 32), 0) AS rank_score,
           least(1.0, cardinality(ARRAY(
               SELECT unnest(tsvector_to_array(e.search_vector))
               INTERSECT SELECT unnest(q.lexemes)))::float / q.asked) AS coverage,
           word_similarity(lower(e.title), lower(:question)) AS title_score
    FROM knowledge_entries e, q
    WHERE e.status <> 'archived'
      AND (:include_drafts OR e.status = 'approved')
      AND ((q.tsq IS NOT NULL AND e.search_vector @@ q.tsq)
           OR word_similarity(lower(e.title), lower(:question)) >= :min_title)
    """
)


@dataclass(frozen=True, slots=True)
class Hit:
    id: uuid.UUID
    title: str
    category: KnowledgeCategory
    content: str
    status: str
    score: float
    signals: dict[str, float]  # the parts of the score, for tuning

    @property
    def confident(self) -> bool:
        return self.score >= CONFIDENT


def expand(question: str) -> str:
    """The question plus trade synonyms for the words in it."""
    lowered = question.lower()
    words = set(_WORD.findall(lowered))
    extra = [
        alt
        for term, alt in SYNONYMS.items()
        if (term in words if " " not in term else term in lowered)
    ]
    return " ".join([question, *extra])


async def search(
    session: AsyncSession, question: str, *, limit: int = 3, include_drafts: bool = False
) -> list[Hit]:
    """Best entries for the question, strongest first. Empty if nothing matches at all."""
    question = question.strip()[:500]
    if not question:
        return []
    rows = await session.execute(
        _SQL,
        {
            "terms": expand(question),
            "question": question,
            "include_drafts": include_drafts,
            "min_title": MIN_TITLE_SIMILARITY,
        },
    )
    hits = [
        Hit(
            id=r.id,
            title=r.title,
            category=KnowledgeCategory(r.category),
            content=r.content,
            status=r.status,
            score=round(
                COVERAGE_WEIGHT * r.coverage
                + RANK_WEIGHT * r.rank_score
                + TITLE_WEIGHT * r.title_score,
                3,
            ),
            signals={
                "coverage": round(float(r.coverage), 3),
                "rank": round(float(r.rank_score), 3),
                "title": round(float(r.title_score), 3),
            },
        )
        for r in rows
    ]
    hits.sort(key=lambda h: h.score, reverse=True)
    return hits[:limit]


# ---- guardrail -------------------------------------------------------------------------

_PRICE = re.compile(r"£\s?\d|\b\d[\d,.]*\s?(?:pounds?|quid|gbp)\b|\bgbp\s?\d", re.IGNORECASE)


def warnings_for(content: str) -> list[str]:
    """Problems the owner should fix before approving. Shown, not enforced."""
    found = []
    if _PRICE.search(content):
        found.append(
            "This mentions a price. The AI only quotes prices from Services & prices, "
            "so put figures there and leave them out of answers."
        )
    return found
