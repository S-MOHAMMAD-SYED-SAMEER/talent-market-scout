# How this project works, in simple English

The agent is a flowchart. Each box (a **node**) is one Python function that does one job. Arrows
(**edges**) decide what runs next. A typed dictionary called the **state** travels through the
boxes, and every box reads it and returns only the fields it changed.

```
START -> intake -> check_clarity --clear, or asked twice already--> plan_search
                     ^       |                                          |
                     |    unclear                                       v
                     +--- clarify (PAUSE)                             fetch <-------+
                                                                        |           |
                                                                        v           |
                                                                   search_tool      |
                                                                        |           |
                                                                        v           |
                                                                dedupe_and_count    |
                                                                  |          |      |
                                          enough, or nothing left |          | too few
                                                                  v          v      |
                              END <- write_brief <- analyse <-----+       broaden --+
```

**The main rule:** Python makes the numbers, the LLM makes the words. The LLM judges clarity,
suggests job titles and chooses searches. Counting and limits are plain Python.

## The files

| File | What it does |
|---|---|
| `scout/config.py` | Reads `.env` and holds every limit (15 postings, 2 retries, 12 credits ...) |
| `scout/state.py` | The typed state. Every field has a one-line comment |
| `scout/llm.py` | Creates Gemini or Claude, and asks for structured answers |
| `scout/schemas.py` | Pydantic models: the exact shape the LLM must answer in |
| `scout/prompts.py` | All prompt text |
| `scout/jsearch.py` | Talks to the jobs API: cache, timeout, retries, credit limit |
| `scout/tools.py` | Wraps the client as the `search_jobs` tool the model can call |
| `scout/stats.py` | Duplicates, relevance, top employers. No LLM |
| `scout/nodes.py` | One function per node |
| `scout/graph.py` | Connects the nodes and holds the two routing decisions |
| `scout/__main__.py` | The command line |
| `tests/` | Saved real responses, a fake LLM and a fake server. No network |

## The nodes

| Node | Uses the LLM? | Job |
|---|---|---|
| `intake` | no | Cleans the request and sets the counters to zero |
| `check_clarity` | yes | Finds role, location, country and so on, and says if that is enough to search. If not, writes 1-3 questions |
| `clarify` | no | Pauses, shows the questions, stores the answers |
| `plan_search` | yes | Lists job titles that mean the same role. Python adds country, target and currency |
| `fetch` | yes | The model decides which searches to make. It only *asks* for them here |
| `search_tool` | no | LangGraph's `ToolNode`. It *runs* the searches the model asked for |
| `dedupe_and_count` | no | Removes duplicates and off-topic titles, counts what is left |
| `broaden` | yes | Suggests more titles and, once only, a wider area |
| `analyse` | no | Simple version for now; the full analysis is Phase 2 |
| `write_brief` | no | Simple version for now; the Pydantic brief is Phase 2 |

## The two decisions (conditional edges)

A conditional edge is a small function that looks at the state and returns the name of the next node.

1. **`route_after_clarity`**: go to `plan_search` if the request is clear, or if we have already
   asked twice. Otherwise go to `clarify`.
2. **`route_after_count`**: go to `analyse` if we have at least 15 relevant postings, or both
   retries are used, or the credits are used. Otherwise go to `broaden`.

Routing functions cannot change the state. That is why `data_is_thin` is set in
`dedupe_and_count`, and the "still unclear" assumption is recorded in `check_clarity`.

## How the pause and resume work

1. `clarify` calls `interrupt({"questions": [...]})`. The graph stops there.
2. The **checkpointer** (`MemorySaver`) has saved the state after every step, under a
   **`thread_id`**. Think of a saved game: the thread id is the save slot.
3. The command line sees `__interrupt__`, prints the questions and reads the answers.
4. It runs the graph again with the **same** `thread_id` and `Command(resume=answers)`.
5. LangGraph loads the saved state and runs `clarify` again **from its first line**. This time
   `interrupt()` returns the answers instead of stopping.
6. `check_clarity` runs again and reads the answers.

**Why are `check_clarity` and `clarify` two nodes?** Because of step 5. If the LLM call were in the
same node, before `interrupt()`, every resume would repeat it.

**What if the answers are vague?** We ask at most twice. Then we continue with the model's best
guess and write it in the assumptions.

**Limit:** `MemorySaver` keeps the state in memory. If the program closes, the paused run is lost.
A database checkpointer would fix that.

## How tool calling works

- `@tool` turns `search_jobs` into something the model can see: a name, a description and typed inputs.
- `bind_tools` gives it to the model. The model replies with *tool calls*, for example
  `search_jobs(title="data analyst", num_pages=1)`. Nothing has run yet.
- `ToolNode` runs those calls and adds the results to `messages`.

The model chooses the titles, how many searches and how many pages. Python then enforces the
limits (3 searches, 2 pages) and sets location, country and date from the plan. This was added
after a real bug: when the plan was widened to "Texas", the model kept copying "Austin, Texas"
from its earlier searches, so broadening did nothing.

The tool returns two things: a short sentence for the model, and the full postings for Python
(called the *artifact*). This keeps thousands of words of job text out of the prompt.

Each `fetch` builds a fresh prompt with a list of the searches already done, instead of replaying
the old conversation. That makes it safe to cut extra tool calls.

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
- **Relevant:** the posting title contains every word of at least one planned title. "Sr. Data-Analyst
  (SQL)" matches "data analyst"; "Data Engineer" does not. It is simple and easy to check, but it
  trusts the planned titles: if the LLM plans a title for a different job, those postings count.

## Switching the LLM

`LLM_PROVIDER` picks Gemini or Claude. Both use LangChain's chat model interface, so no node changes.
Structured answers use `method="json_schema"` because the Claude default forces a tool call, which
Claude Sonnet 5.5 does not allow.

## Questions to practise

1. What happens, step by step, when I type "Engineer, Texas"?
2. Why is `clarify` a separate node?
3. What does the checkpointer save, and what is `thread_id` for?
4. Where does the model decide, and where does Python decide?
5. What happens if JSearch is down for the whole run?
6. Why 15 postings, and what happens with 14?
