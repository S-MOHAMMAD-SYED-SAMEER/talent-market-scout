"""Web page: streamlit run app.py

Streamlit runs this whole file again after every click. Anything that must survive,
such as the paused run, is kept in st.session_state.
"""

import streamlit as st

from scout import config, runner
from scout.llm import LLMUnavailable

STEP_LABELS = {
    "intake": "Read the request",
    "check_clarity": "Checked if the request is clear",
    "clarify": "Received your answers",
    "plan_search": "Planned the job titles",
    "fetch": "Chose the searches",
    "search_tool": "Searched job postings",
    "dedupe_and_count": "Removed duplicates and other jobs",
    "broaden": "Too few postings: broadened the search",
    "analyse_batches": "Read skills and pay in the postings",
    "merge": "Calculated the numbers",
    "write_brief": "Wrote the brief",
    "render": "Finished",
}


def continue_run(step, text) -> None:
    """Start or resume the run, then remember whether it paused, finished or failed."""
    st.session_state.error = ""
    with st.status("Working...", expanded=True) as status:
        try:
            st.session_state.questions = step(text, lambda node: status.write(STEP_LABELS.get(node, node)))
        except LLMUnavailable as error:
            st.session_state.questions = []
            st.session_state.run = None
            st.session_state.error = f"No LLM is available right now. Please try again later. ({error})"
    st.rerun()


def show_request_form() -> None:
    with st.form("request_form"):
        request = st.text_input("Hiring request", placeholder="Data Analyst, Bangalore")
        offline = st.checkbox("Use saved searches only (spends no JSearch credits)")
        submitted = st.form_submit_button("Create brief", type="primary")
    if submitted and request.strip():
        st.session_state.run = runner.new_run(offline)  # a new run gets a new thread_id
        continue_run(st.session_state.run.start, request)
    elif submitted:
        st.warning("Please enter a role and a location.")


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


st.set_page_config(page_title="Talent Market Scout", page_icon=":material/search:")
st.title("Talent Market Scout")
st.write("Enter a role and a location to get a market brief built from real job postings.")

missing = config.missing_settings()
if missing:
    st.error(f"Please fill in these settings in .env: {', '.join(missing)}")
    st.stop()

show_request_form()
if st.session_state.get("error"):
    st.error(st.session_state.error)
elif st.session_state.get("questions"):
    show_questions(st.session_state.questions)
elif st.session_state.get("run"):
    show_brief()
