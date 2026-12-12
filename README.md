# Talent Market Scout Agent

A human-in-the-loop agent built with LangGraph and LangChain. It turns a hiring
request such as "Data Analyst, Bangalore" into a market brief backed by real job postings.

Work in progress: the graph, the clarifying pause and the search loop work. The full analysis
and the structured brief come next.

## Setup (Windows, Python 3.11+)

```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

Fill in `.env`: a RapidAPI key subscribed to JSearch (free Basic plan), and a key for Gemini or Claude.

## Run

```
.venv\Scripts\python.exe -m scout "Data Analyst, Bangalore"
.venv\Scripts\python.exe -m scout "Engineer, Texas"
```

Add `--offline` to use only saved searches and spend no JSearch credits.
A live run spends at most 12 credits; the free plan has 200 per month.

## Test

```
.venv\Scripts\python.exe -m pytest
```

Tests use saved responses and a fake LLM. They never call JSearch or an LLM.

See [docs/LEARN.md](docs/LEARN.md) for how it works.
