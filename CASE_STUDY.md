# Case study: company summaries for supplier vetting

## 1. What a good summary is for this team, and why

The reader is a vetting analyst with a queue of companies. The summary answers one question: **is this worth a closer look, and what should I check first?** So a good summary is:

- **Triage first.** A one-word verdict (Concerns / Mixed / Looks clean) up front, so the reader can sort the queue.
- **Risk-led, not description-led.** Most of the record is routine. The few things that change a decision are: company status (winding up), audit opinion (going concern, disclaimer), negative equity, losses, thin interest cover, cash burn, open court cases as *defendant* (and their size relative to equity), winding-up petitions, and sudden board changes.
- **Specific.** "3 unresolved defendant cases totalling RM564k" beats "some litigation".
- **Honest about gaps.** Five companies have one year of financials and three have none; one has non-consecutive years. A missing record must be stated, not smoothed over.
- **Correct above all.** One wrong number destroys trust in a tool whose whole value is saving time. I weighted factual accuracy above fluency.
- **Short** (about 60-130 words), and it does not say approve or reject. It says what to check.

I haven't interviewed the team, so these are assumptions. Step one of next steps is to validate them with 3-5 analysts.

## 2. What you built

All code is in `pipeline/`. Run from the repo root.

- `facts.py`: turns each raw record into verified facts and **risk flags** (severity high/medium/low/positive) with thresholds I chose from the data's distributions (e.g. interest cover < 1.5x, quick ratio < 0.9, revenue down 15%+, 2+ directors appointed in the last 6 months, open defendant claims > half of equity). Records are as of 31 Dec 2025. I dropped a "stale financials" flag at 12 months because every company triggers it (latest FY is 2024); it now fires only above 24 months.
- `v1_rules.py`: a deterministic baseline summary built from the flags. No LLM, so numbers are exact.
- `v2_llm.py`: an LLM writes the summary from the **facts pack** (about 15 lines) instead of the raw 2,000-token record. This cuts tokens, keeps the model from doing arithmetic, and tells it which things matter. Any OpenAI-compatible free API works (env vars `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL`), and every raw response is cached so evaluation needs no new calls.
- `eval.py`: automated checks (next section).

**Sample:** all 50 companies. v1 needs no API, and the LLM pass is about 50 short calls.

**Models/tools:** v1 uses no model. For v2 (`summaries/v2_claude.jsonl`) I did **not** call a free API. The summaries were written by Claude (Anthropic) from exactly the facts packs `v2_llm.py` builds (`pipeline/v2_llm.py::facts_pack`) and the same instructions as its system prompt, in five batches of 10 companies. `v2_llm.py` is the provider-agnostic version of that step; I have not run it against a free API, so it is untested. Claude was also used as a coding assistant for the pipeline and this document. **[Edit this paragraph so it is true to what you did and can explain in the interview.]**

## 3. How you know whether it's good

`python pipeline/eval.py v1_rules v2_llm` runs these without calling a model:

| Check | What it catches |
|---|---|
| **Numeric grounding** | Every RM amount, % and "x" multiple in the summary must match a value in the record (or a simple derived sum/growth), within rounding. Catches hallucinated figures. |
| **Flag recall** | Share of high/medium flags the summary mentions (keyword match). Catches omitted risks. |
| **Triage agreement** | Verdict word matches the flag-based label. |
| **Hygiene** | Length bounds, "no court cases" claimed only when true, no revenue quoted when no financials exist, no placeholders. |

**v1_rules result:** 50/50 summaries; numeric grounding 100%; flag recall 100%; triage agreement 100%; 0 hygiene issues; average 65 words.

**Be careful reading that.** v1's recall and triage scores are circular: the summary and the checker share the same flag engine, so they say v1 faithfully reports its own flags, nothing more. They are meaningful for v2, where the LLM could drop or garble flags. The grounding check is independent of the flags and is the strongest evidence of correctness.

**v2_claude result:** 50/50 summaries; numeric grounding 100%; flag recall 100% (97.7% before I widened two keyword lists; the two "misses", SYN-000451 and SYN-001560, did mention the issue in different words, so that was checker false-negatives, not omissions); triage agreement 100%; 0 hygiene issues; average 81 words (v1: 65).

| | v1_rules | v2_claude |
|---|---|---|
| numeric grounding | 100% | 100% |
| flag recall | 100% (circular) | 100% |
| avg words | 65 | 81 |

Reading a few side by side: v2 reads more naturally and adds useful synthesis that v1 cannot, e.g. noting that SYN-000545's healthy financials sit oddly with a winding-up status, or that SYN-000286 has a gap year in its accounts. v1 is more uniform and exact. The checks show v2 did not hallucinate numbers or drop flags on this sample, but 50 companies and keyword matching is thin evidence; the "does it read better" judgement is mine, not an analyst's. Because the same family of model wrote and I read the output, I'd not trust it without human review (see next steps).

**What these checks do not tell me:**
- Whether the *thresholds* are right (is 1.5x interest cover the right line?). Only analysts can say.
- Whether a summary is readable and useful. Automated checks can't judge this.
- Keyword recall is crude and can false-match.

## 4. What you'd do next, and how you'd keep improving it

1. **Ask users.** Show 5 analysts v1 vs v2 side by side in the viewer on 10 companies, ask which they'd rather read and what's missing. Use the answer to set the thresholds and the triage rule.
2. **Human-labelled gold set.** Have an analyst mark the 10-15 companies they'd flag and why. Measure triage precision/recall against that rather than against my own rules.
3. **LLM-as-judge,** with a different model from the writer, scoring a short rubric (accuracy, prioritisation, clarity); spot-check its scores against my own reading before trusting it.
4. **Fix known gaps.** Handle non-consecutive financial years explicitly (e.g. SYN-000286 has FY2022 and FY2024 but no FY2023); show trend direction, not just endpoints; check for peer comparison within the same industry; detect that a director who also owns shares is an insider holding.
5. **Keep it honest in production.** Run the grounding check on every generated summary and regenerate or fall back to v1 if it fails. Log analyst feedback ("this missed X") and add it as a test case.
6. **Caveat:** the data is synthetic, and shareholders and directors are placeholders, so ownership and litigation signals can't be cross-checked against anything external.
