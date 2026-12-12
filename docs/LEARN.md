# How this project works, in simple English

The agent is a flowchart. Each box (a **node**) is one Python function that does one job. Arrows
(**edges**) decide what runs next. A typed dictionary called the **state** travels through the
boxes, and every box reads it and returns only the fields it changed.

```
START
  |
intake
  |
check_clarity <------------------+
  |                              |
  +-- unclear --> clarify -------+     PAUSE 1: questions, at most twice
  |
choose_currency                        reads and writes the long-term memory
  |
plan_search
  |
  +-- only if asked --> review_plan    PAUSE 2: approve or edit the plan
  |                          |
fetch <----------------------+---+
  |                              |
search_tool                      |
  |                              |
dedupe_and_count                 |
  |                              |
  +-- too few --> broaden -------+     at most twice
  |
split_batches
  |   \   \
read_batch (one copy per batch, side by side)
  |   /   /
merge                                  waits for all batches
  |
write_brief
  |
render
  |
END
```

**The main rule:** Python makes the numbers, the LLM makes the words. The LLM judges clarity,
suggests job titles, chooses searches, points at skills and pay text, and words the brief. Every
number is calculated in Python, and Python checks what the LLM points at.

## The files

| File | What it does |
|---|---|
| `scout/config.py` | Reads `.env` and holds every limit (15 postings, 2 retries, 12 credits ...) |
| `scout/state.py` | The typed state. Every field has a one-line comment |
| `scout/llm.py` | A small and a better model, Gemini or Claude, with retries and fallbacks |
| `scout/usage.py` | Counts tokens and estimates the cost of a run |
| `scout/schemas.py` | Pydantic models: the exact shape the LLM must answer in |
| `scout/prompts.py` | All prompt text |
| `scout/jsearch.py` | Talks to the jobs API: cache, timeout, retries, credit limit |
| `scout/tools.py` | Wraps the client as the `search_jobs` tool the model can call |
| `scout/relevance.py` | Which postings count for the role, and why others do not. No LLM |
| `scout/pay.py` | Checks pay quotes and turns them into yearly numbers. No LLM |
| `scout/skills.py` | Finds and counts skills in the posting texts. No LLM |
| `scout/stats.py` | Duplicates, recency, salary statistics, confidence, outlook. No LLM |
| `scout/nodes.py` | Nodes that understand the request and gather postings |
| `scout/analysis.py` | Nodes that read postings in batches and calculate the numbers |
| `scout/brief.py` | Nodes that write the brief and turn it into Markdown |
| `scout/graph.py` | Connects the nodes and holds the two routing decisions |
| `scout/memory.py` | Remembers the user's currency between runs, in a small database file |
| `scout/runner.py` | One run: start, pause, resume, save. Shared by the two files below |
| `scout/__main__.py` | The command line |
| `app.py` | The web page (Streamlit) |
| `tests/` | Saved real responses, a fake LLM and a fake server. No network |

## The nodes

| Node | Uses the LLM? | Job |
|---|---|---|
| `intake` | no | Cleans the request and sets the counters to zero |
| `check_clarity` | yes | Finds role, location, country and so on, and says if that is enough to search. If not, writes 1-3 questions |
| `clarify` | no | Pauses, shows the questions, stores the answers |
| `choose_currency` | no | Uses the currency the user wrote, else the remembered one, else the country's own |
| `plan_search` | yes | Lists job titles that mean the same role. Python adds country and target |
| `review_plan` | no | Optional second pause: shows the plan, and continues with the version the user approves |
| `fetch` | yes | The model decides which searches to make. It only *asks* for them here |
| `search_tool` | no | LangGraph's `ToolNode`. It *runs* the searches the model asked for |
| `dedupe_and_count` | no | Removes duplicates and off-topic titles, counts what is left |
| `broaden` | yes | Suggests more titles and, once only, a wider area |
| `split_batches` | no | Puts the postings into groups of 40 |
| `read_batch` | yes | Reads one group; lists skills and their other names, and copies the pay text. Runs once per group, side by side |
| `merge` | no | Joins the batches and calculates every number |
| `write_brief` | yes | Words the facts. Python checks the wording and builds the `MarketBrief` |
| `render` | no | Turns the brief into Markdown |

## The decisions (conditional edges)

A conditional edge is a small function that looks at the state and returns the name of the next node.

1. **`route_after_clarity`**: go to `choose_currency` if the request is clear, or if we have already
   asked twice. Otherwise go to `clarify`.
2. **`route_after_plan`**: go to `review_plan` if the user asked to check the plan, otherwise to `fetch`.
3. **`route_after_count`**: go to `split_batches` if we have at least 15 relevant postings, or both
   retries are used, or the credits are used. Otherwise go to `broaden`.

Routing functions cannot change the state. That is why `data_is_thin` is set in
`dedupe_and_count`, and the "still unclear" assumption is recorded in `check_clarity`.

## How the pause and resume work

1. `clarify` calls `interrupt({"questions": [...]})`. The graph stops there.
2. The **checkpointer** (`MemorySaver`) has saved the state after every step, under a
   **`thread_id`**. Think of a saved game: the thread id is the save slot.
3. `ScoutRun` sees `__interrupt__` and returns the questions. The command line or the web page shows
   them and collects the answers.
4. `ScoutRun.resume` runs the graph again with the **same** `thread_id` and `Command(resume=answers)`.
5. LangGraph loads the saved state and runs `clarify` again **from its first line**. This time
   `interrupt()` returns the answers instead of stopping.
6. `check_clarity` runs again and reads the answers.

**Why are `check_clarity` and `clarify` two nodes?** Because of step 5. If the LLM call were in the
same node, before `interrupt()`, every resume would repeat it.

**What if the answers are vague?** We ask at most twice. Then we continue with the model's best
guess and write it in the assumptions.

**The second pause** works the same way. `review_plan` calls `interrupt({"plan": ...})` and gets the approved
plan back. `apply_edits` keeps the old value for anything empty or unknown. The first title becomes the role,
and a new location becomes the place the brief is about. The user's own titles are trusted: if they type
"business analyst", it counts. The pause is optional, because a clear request must go straight through.
One node cannot hold both pauses, as they happen at different moments.

**Limit:** `MemorySaver` keeps the state in memory. If the program closes, the paused run is lost.
A database checkpointer would fix that.

## Long-term memory: the store

| | Checkpointer (`MemorySaver`) | Store (`SqliteStore`) |
|---|---|---|
| Remembers | The whole state of **one** run | Small facts **across** runs |
| Found by | `thread_id` | a namespace and a key: `("preferences",)`, `"currency"` |
| Lives | in memory | in the file `memory/preferences.db` |

`graph.compile(checkpointer=..., store=...)` connects both. LangGraph gives the store to any node that has a
`store` parameter; only `choose_currency` does.

The LLM may fill in a currency nobody asked for, such as INR for Bangalore. So Python saves it only if the user really
wrote it ("INR", "rupees", "₹"). If the file is damaged, the agent continues with a memory that lasts until it closes.

## How tool calling works

- `@tool` turns `search_jobs` into something the model can see: a name, a description and typed inputs.
- `bind_tools` gives it to the model. The model replies with *tool calls*, for example
  `search_jobs(title="data analyst", num_pages=1)`. Nothing has run yet.
- `ToolNode` runs those calls and adds the results to `messages`.

The model issues the calls and decides how many pages to read. Python sets the location, country and dates, keeps
the titles in plan order, and enforces the limits: 3 searches, 1 page each in the first round and up to 2 later.

**The guardrail:** `fetch` compares the model's calls with the planned titles. If the model skipped one, Python adds that
search, and the run notes say exactly which ("Search added by the guardrail"). A call for a title that is not in the plan
is dropped. This matters: in 10 tries, Gemini Flash-Lite skipped two of three searches 5 times.

Two reasons for this control:

- **Repeatable:** the same plan always gives the same searches. (The plan itself can still differ between runs.)
- **A real bug:** when the plan was widened to "Texas", the model kept copying "Austin, Texas" from its
  earlier searches, so broadening did nothing.

Every search is listed in the run notes with its query, country, pages and result.

The tool returns two things: a short sentence for the model, and the full postings for Python
(called the *artifact*). This keeps thousands of words of job text out of the prompt.

Each `fetch` builds a fresh prompt with only the titles to search now, instead of replaying the old
conversation. That makes it safe to cut or change tool calls.

## The JSearch client

- **Cache:** every good response is saved in `cache/`. The file name comes from the endpoint and
  the parameters, so the same search is free the second time.
- **Credit limit:** one page costs one credit. Credits are counted *before* each attempt, so
  retries can never pass 12 per run. The count is careful: a failed attempt counts too, even if
  JSearch does not bill it.
- **Retries:** timeouts, network problems, HTTP 429 and 5xx are tried up to 3 times with longer
  waits. A wrong key (403) is not retried, because trying again cannot help.
- **Errors:** the tool turns a failure into a message stored in `errors`, and the run continues.
- **`--offline`:** uses the cache only, so it can never spend a credit.

## Duplicates and relevance

- **Duplicate:** same JSearch id, or same title + company + location (a repost with a new id).
- **Relevant title:** the posting title must contain every word of the role. "Lead Data Analyst" is a
  data analyst. "Business Analyst" is not, because "data" is missing. A small table knows that
  developer = engineer, RN = registered nurse and so on.
- **The LLM's suggested titles pass the same test**, so a title for another job is never searched.
- **Seniority:** if the user asked for "senior", titles that say junior or intern are excluded.
  Titles that say nothing are kept.
- Every excluded posting keeps its reason, and the run notes show the counts.
- **Weak spot:** it is strict. "Reporting Analyst" may be the same job as data analyst, but it is
  not counted.

## Reading postings in batches

`split_batches` makes groups of 40. `send_batches` returns one `Send("read_batch", batch)` per group, and LangGraph runs
a copy of `read_batch` for each, side by side. `merge` starts when all of them are done.

- Each copy gets only its own batch, not the whole state.
- They all add to `extracted`. That works because the field has the `add` reducer; without it, LangGraph would
  refuse several writes to one field in the same step.
- At most 4 run at once (`max_concurrency`), to respect rate limits.
- If two batches see a model fail at the same moment, a lock makes sure the fallback switches only once.

With 120 real postings (3 batches), reading took 30 seconds instead of 86. A normal run has one batch, so it gains
nothing there. 250 postings make 7 calls, and `merge` joins the
results. If one batch fails, the others still count and the problem is noted.

Our 12-credit limit allows about 120 postings per run, so this is proven with 250
**made-up** postings in `tests/test_analysis.py`, where the correct totals are known in advance.

## How pay is read

JSearch's salary fields were empty in every posting we saw, but some postings state pay in their text.

1. The LLM returns only a **quote**, for example `"$110,000-$120,000 annually"`.
2. Python checks that the quote is in that posting, word for word. If not, it is rejected.
3. Python reads the numbers, currency and period **from the quote**. The model never types a number.
4. Python converts to one year and one currency (hour x 2080, month x 12 ...). Every conversion is
   written in the assumptions.
5. Rejected: text labelled estimated or predicted, amounts with no clear period, and amounts that
   cannot be a salary (such as "$30 billion").

For each posting we use the middle of its range. From those we take the median and the middle 50%
(P25 to P75). With fewer than 4 salaries we give no range, because it would mean nothing.

**Outliers:** pay above 3 times the median, or below a third of it, is named in the run notes. It stays in
the data, because it may be real ($300/hr in Austin is). The median and the middle 50% hardly move.

Real example: one posting says "65K80K a month", with the dash missing. The parser reads it as 65K
to 80K.

## How skills are counted

The LLM **names** the skills; Python **counts** them. We changed this because Claude Haiku once listed Azure for only 5 of the
8 Austin postings that mention it.

1. The LLM lists the skills of each posting. Python drops any skill that is not written there.
2. The LLM also gives other names for a skill, such as "continuous integration" for CI/CD.
3. `names_to_find` puts all spellings of one skill together (Postgres = PostgreSQL). It ignores an alias that was given for
   two skills, or that is a listed skill itself, because it would mix up the counts.
4. `find_skills` searches every posting for every name: whole words, in any case. A posting counts once per skill, if
   the text has a name **or** the LLM listed the skill for it.
5. `count_skills` ranks them. In a tie, the skill the LLM listed more often comes first.

Text matching has traps, and each has a rule:

| Trap | Real example | Rule |
|---|---|---|
| Names of 1 or 2 letters | "R&D" is not R | Only safe forms count ("R programming", "Golang"); otherwise the LLM decides |
| Ordinary words | "grow and excel" is not Excel | Needs a capital letter |
| The employer's own name | "Employer: AMAZON WEB SERVICES, INC." is not a skill | Removed before searching |
| Longer names | "JavaScript" is not Java | Whole words only |

**Weak spot:** a mention is not always a requirement. "GitHub Copilot" also counts for GitHub.

## How the brief is written

1. Python builds **facts**: ready sentences with numbers and the count of postings behind them.
2. The LLM rewrites them in good English (`BriefWording`).
3. Python compares the numbers. If a sentence has a number that is not in its fact, the Python
   sentence is used instead and the problem is noted.
4. Python adds the confidence tag, salary band, skills, outlook and run notes, and builds a
   `MarketBrief`. Pydantic checks that every field is there and has the right type.

The check covers numbers only. It cannot catch a wrong claim made without a number.

**Confidence** comes from the number of postings behind an insight: High is 30 or more, Medium is 10
to 29, Low is under 10.

**Hiring outlook** counts three signs that hiring is hard: 15 or more employers, at least half of the
dated postings from the last 14 days, and at least half of the titles senior. None or one sign is
Favourable, two is Competitive, three is Hard to fill.

- With under 15 postings the rating is a neutral Competitive, its confidence is Low, and the reason
  says "Tentative: based on only N postings".
- The senior share uses only searches without a level word. We often search for "senior data analyst"
  ourselves, and counting those results would make every market look senior.
- We only see demand: JSearch does not show how many candidates exist.

**Area:** if the search was widened, the brief names the area searched and says how many postings are
really in the requested city. JSearch also returns remote jobs (location "Anywhere") for a city search,
so the brief gives their number too.

## The web page

Streamlit runs `app.py` again from the top after every click, so normal variables are lost. The
`ScoutRun` object is kept in `st.session_state`. It holds the graph, its checkpointer and the
`thread_id`, so pressing **Continue** resumes the same paused run. A new request creates a new
`ScoutRun`.

## The LLM: switching, retries and fallback

`ScoutLLM` has two chains of models:

- **small**, for `ask`: Gemini 3.5 Flash-Lite or Claude Haiku 5.5. It checks the request and reads the postings, which is
  most of the tokens. Python checks its answers, so a cheap model is good enough.
- **writer**, for `write`: Gemini 3.8 Flash or Claude Sonnet 5.5. It words the brief, once per run.

`plan` and `choose_tools` choose the searches. With Claude they use the writer (`writers_plan=True`): planning takes few
tokens, but a bad job title costs a whole search. With Gemini they use the small model, because 3.8 Flash has only 20 free
requests a day.

`LLM_PROVIDER` picks the provider. With `gemini`, the two Gemini models replace each other when one fails, and Claude is
used only if `ALLOW_CLAUDE_FALLBACK=true`, because Claude is never free. With `claude`, Gemini is the fallback.

**Cost:** LangChain calls `UsageMeter.on_llm_end` after every answer. It notes the model and the tokens, and the report at the
end multiplies them by the prices in `config.py`. It is an estimate: the provider's bill is the truth.

Structured answers use `method="json_schema"` because the Claude default forces a tool call, which Claude Sonnet 5.5 does
not allow.

No temperature is set: the Claude 5.5 models reject any custom value, and Gemini 3.5 Flash-Lite ignores it.
That is why repeatability comes from Python.

A `ModelChain` tries a model 3 times with longer waits (this also covers unusable answers). Then it
switches to the next model for the rest of the run and notes it. A used-up *daily* quota is not
retried, because waiting seconds cannot help. If no model works after postings were found, the run
still finishes with Python's own sentences.

## Questions to practise

1. What happens, step by step, when I type "Engineer, Texas"?
2. Why is `clarify` a separate node?
3. What does the checkpointer save, and what is `thread_id` for?
4. Where does the model decide, and where does Python decide?
5. What happens if JSearch is down for the whole run?
6. Why 15 postings, and what happens with 14?
7. How do you know the LLM did not invent a salary, a skill or a number?
8. Why is "Business Analyst" not counted as "Data Analyst"?
9. How did you test 250 postings if the API cannot return them?
10. Why can two runs of the same request still differ a little?
11. Why does the web page keep `ScoutRun` in `st.session_state`?
12. Why is the senior share not counted on every posting?
13. What is the difference between the checkpointer and the store?
14. How does `merge` know that all batches are finished?
15. What happens if the model asks for only one of three planned searches?
16. Why are there two sizes of model?
17. Why is the plan review optional, and what happens if the user deletes every title?
