# Talent Market Scout Agent: write-up

The agent turns a hiring request into a market brief built from real job postings. My main rule:
**Python makes the numbers, the LLM makes the words.**

## Architecture

I used a LangGraph `StateGraph` with a typed state. Each node does one job.

`intake → check_clarity → choose_currency → plan_search → fetch → search_tool → dedupe_and_count → split_batches → read_batch → merge → write_brief → render`

An unclear request goes to `clarify`. Fewer than 15 relevant postings goes to `broaden`, at most twice. The LLM plans
job titles, issues the searches, and points at skills and pay text. Python checks these against the posting, then
calculates everything. Postings are read in parallel batches with Send, and a LangGraph Store remembers the user's
currency between runs.

A full run costs about 2 cents on Claude. Searches are cached, so repeating a search uses no API credits.

| Sample | Postings | State their pay | Outlook |
|---|---|---|---|
| Data Analyst, Bangalore | 27 | 1 (4%), so no salary band | Competitive |
| Engineer, Texas (software engineer, Austin) | 18 | 7 (39%), middle 50% USD 160,775 to 205,682 | Hard to fill |

## Human-in-the-loop

"Engineer, Texas" made the agent ask two questions: which type of engineer, and the whole state or one city. `clarify`
calls `interrupt()`, the checkpointer saves the state, and `Command(resume=answers)` continues the same run. After two
unclear rounds, the agent uses its best guess and records it. The user can also choose to edit the search plan before
any API credit is spent.

## Failure modes

- **It sees demand, not supply.** It cannot see how many candidates exist, and the outlook limits are my judgement.
- **The data is thin.** Each search returns 10 to 20 postings, and many do not state pay. Austin's salary band rests on
  only 7 salaries.
- **Matching is simple.** "Reporting Analyst" is missed for "data analyst". A skill counts when it is mentioned, even if
  it is not required.
- **The LLM doesn't always follow the plan.** It sometimes plans an off-target title or skips a search. Python adds skipped
  searches and drops off-target titles, but a run can still end with fewer postings.
- **The wording check covers numbers only.** Python checks every number in the LLM's summary and insights against the
  computed results. A wrong claim with no new number in it would not be caught.
- **Large runs use made-up data.** Runs with 200+ postings were tested only on 250 synthetic postings, because each real
  run is capped at 12 API credits.

## What's next

1. Ask for more job titles than needed and keep the first three that pass the relevance rule.
2. Add candidate supply data, so the outlook compares both sides of the market.
3. Let an LLM review only the titles that the relevance rule rejects, with a recorded reason.
4. Measure skill names and pay extraction against a small set of postings labelled by hand.
