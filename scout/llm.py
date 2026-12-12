"""Creates the chat model chosen by LLM_PROVIDER in .env."""

import os

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from scout import config

TIMEOUT_SECONDS = 60
MAX_RETRIES = 3


def get_llm() -> BaseChatModel:
    """Return Gemini or Claude behind the same LangChain interface."""
    if config.LLM_PROVIDER == "claude":
        from langchain_anthropic import ChatAnthropic

        return ChatAnthropic(
            model=config.CLAUDE_MODEL,
            api_key=os.environ["ANTHROPIC_API_KEY"],
            max_tokens=16000,
            timeout=TIMEOUT_SECONDS,
            max_retries=MAX_RETRIES,
        )

    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=config.GEMINI_MODEL,
        api_key=os.environ["GOOGLE_API_KEY"],
        temperature=0,
        timeout=TIMEOUT_SECONDS,
        max_retries=MAX_RETRIES,
    )


def ask_structured(llm: BaseChatModel, schema: type[BaseModel], prompt: str) -> BaseModel:
    """Ask the model and get back a filled Pydantic object instead of free text.

    "json_schema" is set explicitly because it works for both providers: the
    Claude default forces a tool call, which Claude Sonnet 5.5 does not allow.
    """
    return llm.with_structured_output(schema, method="json_schema").invoke(prompt)
