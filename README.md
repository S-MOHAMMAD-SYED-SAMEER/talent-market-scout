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
or both.

| `LLM_PROVIDER` | Checks the request, reads postings | Plans the searches | Writes the final wording | If a model fails |
|---|---|---|---|---|
| `gemini` | Gemini 3.5 Flash-Lite | Gemini 3.5 Flash-Lite | Gemini 3.8 Flash | The other Gemini model; Claude only with `ALLOW_CLAUDE_FALLBACK=true` |
| `claude` | Claude Haiku 5.5 | Claude Sonnet 5.5 | Claude Sonnet 5.5 | Gemini, if its key is set |

Gemini has a free tier. Every run ends with its tokens and estimated cost.

## Run

```
.venv\Scripts\python.exe -m scout "Data Analyst, Bangalore"
.venv\Scripts\python.exe -m scout "Engineer, Texas"
```

Or use the web page, which shows the questions as a form and lets you download the JSON:

```
.venv\Scripts\python.exe -m streamlit run app.py
```

To check the search plan before any credit is spent, add `--review-plan`, or tick the box on the web page. You
can change the job titles, location and dates. It is a choice, so a clear request still runs straight through.

Salaries are shown in the country's currency unless you name another ("Data Analyst, Pune, in dollars"). Your choice
is remembered for later runs. Name another currency to change it, or delete it with `--forget-currency` or the button
on the web page.

The command line prints the brief and saves it to `output/`. A live run spends at most 12 credits; the free plan has
200 per month.

Add `--offline` to reuse searches already saved in `cache/` and spend no JSearch credits. A fresh clone has none, so run
the request once without `--offline` first. Offline runs still need both keys in `.env` and still call the LLM.

## Sample runs

Both are real runs, saved in `samples/` as JSON, Markdown, and the questions with their answers. They were made
with the current Claude setup: Haiku 5.5 reads the postings, Sonnet 5.5 plans the searches and writes the wording. Each
used saved searches and cost about two US cents.

| Request | Pause? | Result |
|---|---|---|
| "Data Analyst, Bangalore" | No | 27 postings, pay stated by 1, Competitive |
| "Engineer, Texas" | Yes, 2 questions (answers: software engineer; Austin, Texas) | 18 postings, pay stated by 7, Hard to fill |

## Test

```
.venv\Scripts\python.exe -m pytest
```

Tests use saved responses and a fake LLM. They never call JSearch or an LLM.

## Key decisions

- **Python makes the numbers, the LLM makes the words.** The LLM copies pay text and lists skills;
  Python checks that both are in the posting before counting them. Wording that contains a number
  not found in the facts is replaced.
- **Skill counts come from the text.** The LLM names the skills and their other names ("continuous integration" for
  CI/CD). Python then counts the postings that mention them, so a skill the LLM overlooks in one posting still counts.
- **Traceable.** The JSON lists every posting behind the numbers, with its link, skills and pay quote.
- **Repeatable searches.** Python fixes the job titles, their order, the location and the dates. The
  model issues the tool calls and decides how many pages to read. If it skips a planned search, Python
  adds it. The run notes list every search, and which ones were added.
- **Two sizes of model.** A small, cheap model does the reading and planning, because Python checks its work. The
  better model is used once, for the wording.
- **JSearch instead of Adzuna.** Adzuna's free access was too small for this project. Only stated pay
  is used, never JSearch's salary estimates.

- **Batches run side by side.** Postings are read 40 at a time with LangGraph's `Send`, at most 4 batches at once.

## Confidence tags

| Tag | Postings behind the insight | Why |
|---|---|---|
| High | 30 or more | One unusual posting barely moves a share or a median |
| Medium | 10 to 29 | The direction is useful, but a few postings can shift it |
| Low | under 10 | A single employer can change the result |

## Known limitations

- **A sample, not the whole market.** Searches return the first 10 to 20 results each.
- **Runs are similar, not identical.** Temperature 0 is not available: the Claude 5.5 models reject it and
  Gemini 3.5 Flash-Lite ignores it. The planned titles and the skills the LLM names can vary a little, and
  more if the fallback model takes over in the middle of a run.
- **Pay is often missing**, especially in India: 1 of 27 Bangalore data analyst postings stated it. The
  brief then says there is not enough data instead of guessing.
- **More than 200 postings is tested with made-up data.** A run is capped at 12 credits
  (about 120 postings) to protect the free plan's 200 per month, so batching (40 postings per LLM
  call, then merge) is proven with 250 synthetic postings, not with a real run.
- **The outlook sees demand only.** JSearch does not show how many candidates are available. Its limits
  (in `scout/config.py`) are our judgement, not an industry standard.
- **A widened search mixes places.** With too few postings the agent searches the whole state once. The
  brief then names the area searched and how many postings are in the requested city.
- **A city search also returns remote jobs.** They count as relevant, and the brief says how many there
  are (6 of 18 in the Austin sample).
- **Extreme salaries are kept.** Pay above 3 times the median, or below a third of it, is flagged in the run
  notes as a possible outlier. The median and the middle 50% limit its effect.
- **A mention is not always a requirement.** Skill counts include any mention in the text, so "GitHub Copilot" also
  counts for GitHub.
- **Relevance is strict.** A posting counts only if its title contains the role's words, so some
  equivalent titles are missed.
- **Exchange rates are fixed** in `scout/config.py` (11 December 2026).
- **One user.** The remembered currency is shared by everyone who uses the same installation.
- **Paused runs live in memory** and are lost if the program closes.

See [docs/LEARN.md](docs/LEARN.md) for how each part works, and [docs/WRITEUP.md](docs/WRITEUP.md) for the one-page
write-up.
