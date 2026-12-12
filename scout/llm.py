"""Talks to the LLM: Gemini or Claude, with retries and a fallback to the other one."""

import os
from collections.abc import Callable
from threading import Lock

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from scout import config

TIMEOUT_SECONDS = 60
MAX_ATTEMPTS = 3


class LLMUnavailable(Exception):
    """Every configured model failed."""


class ScoutLLM:
    """Asks the first model; if it keeps failing, uses the next one for the rest of the run."""

    def __init__(
        self,
        models: list[tuple[str, BaseChatModel]],
        retry_wait=wait_exponential(multiplier=2, max=20),  # 2 s, then 4 s
    ):
        self.models = models  # (name, model) pairs, in order of preference
        self.retry_wait = retry_wait
        self.current = 0  # index of the model in use
        self.problems: list[str] = []  # shown in the run notes
        self._lock = Lock()  # several batches may call the model at once

    def ask(self, schema: type[BaseModel], prompt: str) -> BaseModel:
        """Return a filled Pydantic object instead of free text.

        "json_schema" is set explicitly because it works for both providers: the
        Claude default forces a tool call, which Claude Sonnet 5.5 does not allow.
        """
        return self._call(
            lambda model: model.with_structured_output(schema, method="json_schema").invoke(prompt)
        )

    def choose_tools(self, tools: list[BaseTool], prompt: str) -> AIMessage:
        """Let the model decide which tool calls to make."""
        return self._call(lambda model: model.bind_tools(tools).invoke(prompt))

    def _call(self, request: Callable[[BaseChatModel], object]):
        while True:
            tried = self.current
            name, model = self.models[tried]
            retrying = Retrying(
                retry=retry_if_exception(worth_retrying),
                stop=stop_after_attempt(MAX_ATTEMPTS),
                wait=self.retry_wait,
                reraise=True,
            )
            try:
                return retrying(self._ask_once, request, model)
            except Exception as error:  # providers raise many different types
                problem = f"{name} failed ({describe(error)})"
                if tried + 1 == len(self.models):
                    raise LLMUnavailable(problem) from error
                with self._lock:
                    if self.current == tried:  # otherwise another batch has already switched
                        self.current += 1
                        self.problems.append(f"{problem}; switched to {self.models[self.current][0]}")

    @staticmethod
    def _ask_once(request, model):
        answer = request(model)
        if answer is None:
            raise ValueError("the model returned no usable answer")
        return answer


def describe(error: Exception) -> str:
    """A short reason for the run notes instead of a page of provider details."""
    if "429" in str(error):
        return "rate limit or free quota reached, HTTP 429"
    short = str(error).split("{")[0].strip()  # drop the raw JSON some providers add
    return f"{type(error).__name__}: {short[:120]}"


def worth_retrying(error: BaseException) -> bool:
    """Waiting a few seconds helps with everything except a used-up DAILY quota."""
    return "PerDay" not in str(error)


def get_llm() -> ScoutLLM:
    """LLM_PROVIDER first; the other provider is the fallback if its key is set."""
    makers = {"gemini": make_gemini, "claude": make_claude}
    order = sorted(makers, key=lambda name: name != config.LLM_PROVIDER)
    available = [name for name in order if os.getenv(config.LLM_KEY_NAMES[name], "").strip()]
    return ScoutLLM([(name, makers[name]()) for name in available])


# The models' own retries are switched off, because ScoutLLM already retries.
# No temperature is set: Claude Sonnet 5.5 rejects it, and Gemini 3.5 Flash-Lite ignores it.


def make_gemini() -> BaseChatModel:
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=config.GEMINI_MODEL,
        api_key=os.environ["GOOGLE_API_KEY"].strip(),
        timeout=TIMEOUT_SECONDS,
        max_retries=1,  # here this means one attempt
    )


def make_claude() -> BaseChatModel:
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=config.CLAUDE_MODEL,
        api_key=os.environ["ANTHROPIC_API_KEY"].strip(),
        max_tokens=16000,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )
