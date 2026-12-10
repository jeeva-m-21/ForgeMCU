"""Natural language → validated FirmwareSpec (the CLI's "just describe it" entry point)."""
from __future__ import annotations

import json
from typing import Optional

from pydantic import ValidationError

from .agents.parsing import strip_fences
from .llm import LLMClient
from .prompts import PromptLibrary
from .spec import FirmwareSpec


class IntakeError(ValueError):
    pass


def _parse(raw: str) -> FirmwareSpec:
    text = strip_fences(raw)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise IntakeError("no JSON object in the model's answer")
    try:
        return FirmwareSpec.model_validate(json.loads(text[start: end + 1]))
    except (ValueError, ValidationError) as exc:
        raise IntakeError(str(exc)) from None


def spec_from_text(description: str, llm: LLMClient, prompts: PromptLibrary, attempts: int = 2) -> FirmwareSpec:
    feedback: Optional[str] = None
    for _ in range(attempts):
        prompt = prompts.render(
            "intake", {"task": "intake"}, description=description.strip(),
            feedback=f"\nYour previous answer was invalid: {feedback}\nFix it." if feedback else "",
        )
        try:
            return _parse(llm.generate(prompt, system=prompts.system))
        except IntakeError as exc:
            feedback = str(exc)[:800]
    raise IntakeError(f"could not turn the description into a valid spec: {feedback}")
