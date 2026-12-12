"""Web page: streamlit run app.py

Streamlit runs this whole file again after every click. Anything that must survive,
such as the paused run, is kept in st.session_state.
"""

from functools import partial
from typing import get_args

import streamlit as st

from scout import config, memory, runner
from scout.llm import LLMUnavailable
from scout.schemas import DatePosted

STEP_LABELS = {
    "intake": "Read the request",
    "check_clarity": "Checked if the request is clear",
    "clarify": "Received your answers",
    "choose_currency": "Chose the currency",
    "plan_search": "Planned the job titles",
    "review_plan": "Received your search plan",
    "fetch": "Chose the searches",
    "search_tool": "Searched job postings",
    "dedupe_and_count": "Removed duplicates and other jobs",
    "broaden": "Too few postings: broadened the search",
    "split_batches": "Split the postings into batches",
    "read_batch": "Read skills and pay in one batch",
    "merge": "Calculated the numbers",
    "write_brief": "Wrote the brief",
    "render": "Finished",
}


def continue_run(step, *inputs) -> None:
    """Start or resume the run, then remember whether it paused, finished or failed."""
    st.session_state.error = ""
    with st.status("Working...", expanded=True) as status:
        try:
            st.session_state.pause = step(*inputs, on_step=lambda node: status.write(STEP_LABELS.get(node, node)))
        except LLMUnavailable as error:
            st.session_state.pause = None
            st.session_state.run = None
            st.session_state.error = f"No LLM is available right now. Please try again later. ({error})"
    st.rerun()


def show_request_form() -> None:
    with st.form("request_form"):
        request = st.text_input("Hiring request", placeholder="Data Analyst, Bangalore")
        offline = st.checkbox("Use saved searches only (spends no JSearch credits)")
        review = st.checkbox("Let me check the search plan before searching")
        submitted = st.form_submit_button("Create brief", type="primary")
    if submitted and request.strip():
        st.session_state.run = run = runner.new_run(offline)  # a new run gets a new thread_id
        continue_run(partial(run.start, review_plan=review), request)
    elif submitted:
        st.warning("Please enter a role and a location.")


def show_remembered_currency() -> None:
    store = memory.open_store(config.MEMORY_FILE)
    code = memory.remembered_currency(store)
    if code:
        st.caption(f"Salaries are shown in {code}, as you asked before. Name another currency to change it.")
        if st.button(f"Forget {code}"):
            memory.forget_currency(store)
            st.rerun()


def show_questions(questions: list[str]) -> None:
    """The graph is paused. Continue resumes the SAME run, so the same thread_id."""
    run = st.session_state.run
    pause = run.pauses  # part of the key, so a second round of questions starts with empty fields
    st.info("I need a little more detail before searching.")
    with st.form("answer_form"):
        answers = [st.text_input(question, key=f"answer_{pause}_{number}") for number, question in enumerate(questions)]
        submitted = st.form_submit_button("Continue", type="primary")
    if submitted:
        continue_run(run.resume, [answer.strip() or "(no answer)" for answer in answers])


def show_plan(plan: dict) -> None:
    """The graph is paused a second way: the user approves or edits the search plan."""
    run = st.session_state.run
    st.info(f"This is the search plan. Change anything you like. {runner.PLAN_HINT}")
    with st.form("plan_form"):
        titles = st.text_area("Job titles, one per line", "\n".join(plan["title_variants"]), key=f"titles_{run.pauses}")
        location = st.text_input(f"Location (country: {plan['country']})", plan["location"], key=f"location_{run.pauses}")
        dates = get_args(DatePosted)
        date_posted = st.selectbox("Posted within", dates, dates.index(plan["date_posted"]), key=f"dates_{run.pauses}")
        submitted = st.form_submit_button("Approve and search", type="primary")
    if submitted:
        approved = {"title_variants": titles.splitlines(), "location": location, "date_posted": date_posted}
        continue_run(run.resume, approved)


def show_brief() -> None:
    run = st.session_state.run
    page = run.markdown.replace("$", "\\$")  # Streamlit reads $...$ as a formula
    st.markdown(page.replace("\n## ", "\n#### ").replace("# Talent", "## Talent", 1))  # smaller headings
    st.download_button(
        "Download JSON",
        data=runner.to_json(run.brief),
        file_name=f"{runner.file_name(run.brief)}.json",
        mime="application/json",
    )
    st.caption(f"JSearch credits used in this run: {run.client.credits_used} of {config.MAX_CREDITS_PER_RUN} allowed")
    st.caption(run.llm.usage.report().replace("$", "\\$").replace("\n", "  \n"))  # two spaces keep the line break


st.set_page_config(page_title="Talent Market Scout", page_icon=":material/search:")
st.title("Talent Market Scout")
st.write("Enter a role and a location to get a market brief built from real job postings.")

missing = config.missing_settings()
if missing:
    st.error(f"Please fill in these settings in .env: {', '.join(missing)}")
    st.stop()

show_request_form()
show_remembered_currency()
pause = st.session_state.get("pause")
if st.session_state.get("error"):
    st.error(st.session_state.error)
elif pause and "plan" in pause:
    show_plan(pause["plan"])
elif pause:
    show_questions(pause["questions"])
elif st.session_state.get("run"):
    show_brief()
