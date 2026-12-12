# Talent Market Scout Agent: write-up

The agent turns a hiring request into a market brief built from real job postings. One rule shaped the design:
**Python makes the numbers, the LLM makes the words.**

## Architecture

A LangGraph `StateGraph` with a typed state. Each node does one job and returns only the fields it changed.

`intake → check_clarity → choose_currency → plan_search → fetch → search_tool → dedupe_and_count → split_batches → read_batch → merge → write_brief → render`

Conditional edges make the decisions. An unclear request goes to `clarify`. Fewer than 15 relevant postings goes to
`broaden`, at most twice. Batches of 40 postings are read in parallel with `Send`. The LLM judges clarity, plans job
titles, issues the search calls, and points at skills and pay text. Python checks that each skill and pay quote is really
in the posting, then calculates everything. The JSON brief links every posting behind the numbers.

| Sample | Postings | State their pay | Outlook |
|---|---|---|---|
| Data Analyst, Bangalore | 27 | 1 (4%), so no salary band | Competitive |
| Engineer, Texas (software engineer, Austin) | 18 | 7 (39%), middle 50% USD 160,775 to 205,682 | Hard to fill |

## Human-in-the-loop

"Engineer, Texas" made the agent ask two questions: which type of engineer, and the whole state or one city. `clarify`
calls `interrupt()`, and the checkpointer keeps the state under a `thread_id`. `Command(resume=answers)` continues the same
run. LangGraph runs a paused node again from its first line, so the LLM check sits in a separate node and is not
repeated. After two vague rounds the agent continues with its best guess and records it as an assumption.
An optional second pause lets the user edit the search plan before any API credit is spent. A LangGraph `Store` on disk
remembers the user's currency for later runs.

## Failure modes

- **It sees demand, not supply.** The outlook uses employers, recency and senior titles. It cannot see how many candidates
  exist, and its limits are my judgement. Austin is a close call: 16 employers against a limit of 15.
- **The sample is small.** Each search returns 10 to 20 postings. Austin's salary band rests on 7 salaries, and 6 of its 18
  postings are remote jobs.
- **Pay is often missing or odd.** One Austin posting offers $300/hr, or USD 624,000 a year. It is flagged and kept; the
  median (USD 177,000) hardly moves.
- **Relevance is strict.** A title must contain the role's words, so "Reporting Analyst" is missed for "data analyst".
- **Runs can differ.** The LLM plans the job titles. If one is for another job it is dropped, and only two searches run.
  With Claude Haiku, Bangalore then had 20 postings, not 27. Sonnet now plans; Gemini still does this at times.
- **A cheap model overlooks skills.** In one run Haiku listed Azure for 5 of the 8 Austin postings that mention it. Now the LLM only
  names the skills and Python counts them in the text. A mention is not always a requirement, though.
- **Models skip steps.** Gemini skipped planned searches in 5 of 10 tries. A guardrail now adds them and names each one.
- **The wording check covers numbers only.** A wrong claim without a number would pass.
- **Over 200 postings is proven only with 250 made-up postings**, because a run is capped at 12 API credits.

## What's next

1. Ask for more job titles than needed and keep the first three that pass the relevance rule.
2. Add candidate supply data, so the outlook compares both sides of the market.
3. Let an LLM review only the titles that the relevance rule rejects, with a recorded reason.
4. Measure skill names and pay extraction against a small set of postings labelled by hand.
5. Keep paused runs in a database, so they survive a restart.
