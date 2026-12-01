# 05 — HVAC knowledge engine

*Built in Phase 6. Code: `backend/app/knowledge/`, tool `answer_question`, dashboard page Knowledge.*

## Two retrieval paths
| Information | Source of truth |
|---|---|
| Prices, package inclusions, hours, postcode coverage, availability | Structured SQL tools (never the knowledge base) |
| FAQs, policies, warranty wording, what to expect, brands | `knowledge_entries`, approved only |
| Booking confirmation | Transactional booking API only |

## Approval flow
1. Owner or manager writes an answer (question + answer + type). It is saved as a **draft**.
2. Drafts are never searched for the AI. The "Test the AI's answer" box can preview them.
3. **Approve** makes it live.
4. Editing a live answer creates a new draft version (`replaces_id`, `version + 1`). The live
   version keeps answering until the draft is approved, which archives it in the same transaction.
5. **Archive** withdraws an answer; it is kept for the record and never searched.
6. Every change is in the audit log. Engineers can read but not change answers.

Answers that mention a price (£ figures, "pounds") get a warning: prices belong in
Services & prices, where they are quoted exactly.

## Search (decision D14)
One SQL query per question, filtered by tenant (RLS) and `status = 'approved'`. Score =
- **coverage** (×1.0): share of the question's words (stemmed, stop words removed) found in the entry;
- **full-text rank** (×0.5): `ts_rank_cd` over title (weight A) + content (weight B), question words OR-ed;
- **title similarity** (×0.5): `pg_trgm` word similarity, for typos and near-misses.

The question is first expanded with trade synonyms (combi/combination, CO/carbon monoxide,
guarantee/warranty, CP12/landlord certificate, finance/payment...), in `search.py`.

Below the threshold (`CONFIDENT = 0.85`, tuned on the demo answers: weakest right answer 0.89,
strongest wrong 0.73) the tool returns `found: false`. The AI then says it will check with the
team and offers a callback; it never answers from general knowledge.

## Unanswered questions
Each `found: false` is logged in `knowledge_gaps` with the call. The owner sees them on the
Knowledge page ("Write an answer" pre-fills the question) and as a count in the daily report.
They are callers' own words, so they are deleted with transcripts after the retention period.

## Known limits of text search
- Paraphrases that share no words with the answer ("is my boiler covered if it breaks" vs a
  warranty answer) are missed. The AI offers a callback, which is safe but not ideal.
- Shared common words can mislead: "how long does a boiler service take" matches the warranty
  text ("as long as the boiler is serviced"). The tool tells the AI to treat answers that don't
  actually answer the question as not found.

## Production upgrade: hybrid search (at the first client)
1. Pick an embedding provider with a data processing agreement and no-training terms (paid
   Gemini or OpenAI, well under £1/month per client), or a self-hosted model on the Oracle server.
2. `CREATE EXTENSION vector`; add an `embedding vector(n)` column and HNSW index; set
   `embedding_model` on each entry; embed on approve (worker job), re-embed on model change.
3. In `search()`, embed the question and fuse the vector ranking with the text ranking
   (reciprocal rank fusion). Callers of `search()` don't change.
4. Per client: about 20 real test questions with expected answers, run after every content or
   model change; retune `CONFIDENT` from those.

## Later
- Upload PDF / Word to draft answers (needs `pypdf`, `python-docx`).
