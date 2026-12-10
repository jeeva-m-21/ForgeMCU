"""Google Gemini through LangChain."""
from __future__ import annotations

import logging

from . import LLMConfig

logger = logging.getLogger("forgemcu.llm.gemini")


class GeminiLLM:
    provider = "gemini"

    def __init__(self, config: LLMConfig):
        from langchain_google_genai import ChatGoogleGenerativeAI

        self.model = config.model or "gemini-2.5-flash"
        self._chat = ChatGoogleGenerativeAI(
            model=self.model,
            google_api_key=config.api_key,
            temperature=config.temperature,
            max_retries=3,
            max_output_tokens=config.max_output_tokens,
        )

    def generate(self, prompt: str, system: str = "") -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        messages = ([SystemMessage(content=system)] if system else []) + [HumanMessage(content=prompt)]
        response = self._chat.invoke(messages)
        content = getattr(response, "content", response)
        if isinstance(content, list):  # multi-part responses
            content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
        return str(content)
