"""Turn raw LLM output into files. Never guesses by splitting text in half:
when the structure cannot be recovered, callers get an explicit empty part."""
from __future__ import annotations

import json
import re
from typing import List, Tuple

_FENCE = re.compile(r"```[ \t]*([A-Za-z0-9_+.-]*)[^\n]*\n(.*?)```", re.DOTALL)


def code_blocks(text: str) -> List[Tuple[str, str]]:
    """Return (language, body) for every fenced block."""
    return [(lang.lower(), body.strip("\n")) for lang, body in _FENCE.findall(text)]


def strip_fences(text: str) -> str:
    blocks = code_blocks(text)
    if not blocks:
        return text.strip()
    return max((b for _, b in blocks), key=len)


def _between(text: str, start: str, end: str | None) -> str:
    part = text.split(start, 1)[1]
    if end and end in part:
        part = part.split(end, 1)[0]
    return strip_fences(part)


def _looks_like_header(code: str) -> bool:
    return bool(re.search(r"#\s*ifndef\s+\w+_H\b|#\s*pragma\s+once", code)) and not re.search(r"^\w[\w\s\*]*\([^;]*\)\s*\{", code, re.M)


def split_header_source(raw: str, module_id: str) -> Tuple[str, str]:
    """Return (header, source). Either may be empty if not present in the output."""
    if "###HEADER###" in raw and "###SOURCE###" in raw:
        head_first = raw.index("###HEADER###") < raw.index("###SOURCE###")
        header = _between(raw, "###HEADER###", "###SOURCE###" if head_first else None)
        source = _between(raw, "###SOURCE###", "###HEADER###" if not head_first else None)
        return header, source

    try:
        data = json.loads(strip_fences(raw))
        if isinstance(data, dict) and ("header" in data or "source" in data):
            return str(data.get("header", "")), str(data.get("source", ""))
    except (json.JSONDecodeError, ValueError):
        pass

    blocks = [b for _, b in code_blocks(raw)] or [raw.strip()]
    headers = [b for b in blocks if _looks_like_header(b)]
    sources = [b for b in blocks if b not in headers]
    return (headers[0] if headers else ""), ("\n\n".join(sources) if sources else "")


def extract_single_file(raw: str) -> str:
    return strip_fences(raw)


def split_tests(raw: str) -> Tuple[str, str]:
    """Return (test_code, test_cases_markdown)."""
    if "###TEST_CODE###" in raw:
        code = _between(raw, "###TEST_CODE###", "###TEST_CASES###")
        cases = raw.split("###TEST_CASES###", 1)[1].strip() if "###TEST_CASES###" in raw else ""
        return code, cases
    blocks = code_blocks(raw)
    c_blocks = [b for lang, b in blocks if lang in ("", "c", "cpp", "c++")]
    return (max(c_blocks, key=len) if c_blocks else strip_fences(raw)), ""
