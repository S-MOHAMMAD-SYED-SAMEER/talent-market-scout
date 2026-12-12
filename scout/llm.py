"""Talks to the LLMs: a cheap model and a better one, with retries and fallbacks."""

import os
from collections.abc import Callable
from threading import Lock

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel
from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_exponential

from scout import config
from scout.usage import UsageMeter

TIMEOUT_SECONDS = 60
MAX_ATTEMPTS = 3


class LLMUnavailable(Exception):
    """Every configured model failed."""


class ModelChain:
    """Asks the first model; if it keeps failing, uses the next one for the rest of the run."""

    def __init__(self, models: list[tuple[str, BaseChatModel]], retry_wait, problems: list[str]):
        self.models = models  # (name, model) pairs, in order of preference
        self.retry_wait = retry_wait
        self.problems = problems
        self.current = 0  # index of the model in use
        self._lock = Lock()  # several batches may call the model at once

    def call(self, request: Callable[[BaseChatModel], object]):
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


class ScoutLLM:
    """A cheap model for reading, and a better one for the final wording and, with Claude, the planning."""

    def __init__(
        self,
        models: list[tuple[str, BaseChatModel]],
        writers: list[tuple[str, BaseChatModel]] | None = None,  # None: the same models write too
        writers_plan: bool = False,  # True: the better model also plans the searches
        retry_wait=wait_exponential(multiplier=2, max=20),  # 2 s, then 4 s
    ):
        self.models = models
        self.problems: list[str] = []  # shown in the run notes
        self.usage = UsageMeter()
        self.small = ModelChain(models, retry_wait, self.problems)
        self.writer = ModelChain(writers, retry_wait, self.problems) if writers else self.small
        self.planner = self.writer if writers_plan else self.small

    def ask(self, schema: type[BaseModel], prompt: str) -> BaseModel:
        """Return a filled Pydantic object instead of free text."""
        return self.small.call(self._fill(schema, prompt))

    def plan(self, schema: type[BaseModel], prompt: str) -> BaseModel:
        """Like `ask`, for choosing what to search: few tokens, but the whole brief depends on it."""
        return self.planner.call(self._fill(schema, prompt))

    def write(self, schema: type[BaseModel], prompt: str) -> BaseModel:
        """Like `ask`, with the better model. Used once per run."""
        return self.writer.call(self._fill(schema, prompt))

    def choose_tools(self, tools: list[BaseTool], prompt: str) -> AIMessage:
        """Let the model decide which tool calls to make."""
        return self.planner.call(lambda model: model.bind_tools(tools).invoke(prompt, self._config))

    def _fill(self, schema: type[BaseModel], prompt: str) -> Callable[[BaseChatModel], BaseModel]:
        """"json_schema" is set explicitly because it works for every model we use: the
        Claude default forces a tool call, which Claude Sonnet 5.5 does not allow."""
        return lambda model: model.with_structured_output(schema, method="json_schema").invoke(prompt, self._config)

    @property
    def _config(self) -> dict:
        return {"callbacks": [self.usage]}  # counts the tokens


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
    """The models of LLM_PROVIDER first, then the fallbacks we have a key for."""
    gemini = [config.GEMINI_SMALL, config.GEMINI_WRITER] if has_key("gemini") else []
    claude = [config.CLAUDE_SMALL, config.CLAUDE_WRITER] if has_key("claude") else []
    if config.LLM_PROVIDER == "claude":
        small, writers = claude[:1] + gemini, claude[1:] + gemini[::-1]
    else:
        if not config.ALLOW_CLAUDE_FALLBACK:
            claude = []
        small, writers = gemini + claude[:1], gemini[::-1] + claude[1:]
    return ScoutLLM(
        [(name, make_model(name)) for name in small],
        [(name, make_model(name)) for name in writers],
        writers_plan=config.LLM_PROVIDER == "claude",
    )


def has_key(provider: str) -> bool:
    return bool(os.getenv(config.LLM_KEY_NAMES[provider], "").strip())


def make_model(name: str) -> BaseChatModel:
    return make_claude(name) if name.startswith("claude") else make_gemini(name)


# The models' own retries are switched off, because ScoutLLM already retries.
# No temperature is set: Claude 5.5 models reject it, and Gemini 3.5 Flash-Lite ignores it.


def make_gemini(name: str) -> BaseChatModel:
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=name,
        api_key=os.environ["GOOGLE_API_KEY"].strip(),
        timeout=TIMEOUT_SECONDS,
        max_retries=1,  # here this means one attempt
    )


def make_claude(name: str) -> BaseChatModel:
    from langchain_anthropic import ChatAnthropic

    return ChatAnthropic(
        model=name,
        api_key=os.environ["ANTHROPIC_API_KEY"].strip(),
        max_tokens=16000,
        timeout=TIMEOUT_SECONDS,
        max_retries=0,
    )
