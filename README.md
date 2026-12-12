# Talent Market Scout Agent

A human-in-the-loop agent built with LangGraph and LangChain. It turns a hiring request such as
"Data Analyst, Bangalore" into a market brief (JSON and Markdown) backed by real job postings:
how many there are, what they pay, which skills they ask for, and how hard the role is to hire.

If the request is unclear ("Engineer, Texas"), it pauses, asks 1 to 3 questions and continues from
the same point.

## Setup (Windows, Python 3.11+)

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Fill in `.env`: a RapidAPI key subscribed to JSearch (free Basic plan), and a key for Gemini, Claude
or both. With both keys, the second provider is the fallback when the first one fails.

## Run

```
.venv\Scripts\python.exe -m scout "Data Analyst, Bangalore"
.venv\Scripts\python.exe -m scout "Engineer, Texas"
```

The brief is printed and saved to `output/`. Add `--offline` to use only saved searches and spend no
JSearch credits. A live run spends at most 12 credits; the free plan has 200 per month.

## Test

```
.venv\Scripts\python.exe -m pytest
```

Tests use saved responses and a fake LLM. They never call JSearch or an LLM.

## Key decisions

- **Python makes the numbers, the LLM makes the words.** The LLM copies pay text and lists skills;
  Python checks that both are in the posting before counting them. Wording that contains a number
  not found in the facts is replaced.
- **Traceable.** The JSON lists every posting behind the numbers, with its link, skills and pay quote.
- **JSearch instead of Adzuna.** Adzuna's free access was too small for this project. Only stated pay
  is used, never JSearch's salary estimates.

## Confidence tags

| Tag | Postings behind the insight | Why |
|---|---|---|
| High | 30 or more | One unusual posting barely moves a share or a median |
| Medium | 10 to 29 | The direction is useful, but a few postings can shift it |
| Low | under 10 | A single employer can change the result |

## Known limitations

- **A sample, not the whole market.** Searches return the first 10 to 20 results. Which searches run
  is the model's choice, so two runs of the same request can analyse different postings.
- **Pay is often missing**, especially in India: 1 of 27 Bangalore data analyst postings stated it. The
  brief then says there is not enough data instead of guessing.
- **More than 200 postings is tested with made-up data.** A run is capped at 12 credits
  (about 120 postings) to protect the free plan's 200 per month, so batching (40 postings per LLM
  call, then merge) is proven with 250 synthetic postings, not with a real run.
- **The outlook sees demand only.** JSearch does not show how many candidates are available.
- **Relevance is strict.** A posting counts only if its title contains the role's words, so some
  equivalent titles are missed.
- **Exchange rates are fixed** in `scout/config.py` (11 December 2026).
- **Paused runs live in memory** and are lost if the program closes.

See [docs/LEARN.md](docs/LEARN.md) for how each part works.
