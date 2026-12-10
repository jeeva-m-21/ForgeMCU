"""Section-level keyword retrieval over the embedded-systems knowledge base (rag_docs/).

Documents are split into `##` sections; sections are scored by query-term hits,
document keyword matches, module-type mapping and document priority. Results are
ranked relatively (best first) instead of being cut by a fixed absolute threshold.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    "the a an and or is in to of for with how what when where should be on by it this that as at from are use using module code generate".split()
)
_PRIORITY = {"CRITICAL": 1.0, "HIGH": 0.8, "MEDIUM": 0.6, "LOW": 0.4}


def _terms(text: str) -> List[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 1]


@dataclass(frozen=True)
class Passage:
    doc_id: str
    title: str
    heading: str
    text: str
    score: float


@dataclass
class _Section:
    doc_id: str
    title: str
    heading: str
    text: str
    tf: Dict[str, int]


class Retriever:
    def __init__(self, docs_dir: Path, max_chars_per_passage: int = 1800):
        self.docs_dir = Path(docs_dir)
        self.max_chars = max_chars_per_passage
        self.meta: Dict = {}
        self.docs: Dict[str, Dict] = {}
        self.sections: List[_Section] = []
        self._load()

    def _load(self) -> None:
        meta_path = self.docs_dir / "RAG_METADATA.json"
        if not meta_path.is_file():
            return
        try:
            self.meta = json.loads(meta_path.read_text(encoding="utf-8")).get("rag_metadata", {})
        except json.JSONDecodeError:
            return
        for info in self.meta.get("documents", []):
            path = self.docs_dir / info.get("filename", "")
            if not path.is_file():
                continue
            self.docs[info["id"]] = info
            for heading, body in self._split(path.read_text(encoding="utf-8")):
                tf: Dict[str, int] = {}
                for t in _terms(heading + " " + body):
                    tf[t] = tf.get(t, 0) + 1
                self.sections.append(_Section(info["id"], info.get("title", info["id"]), heading, body, tf))

    @staticmethod
    def _split(text: str) -> List[tuple]:
        parts = re.split(r"(?m)^##\s+", text)
        out = []
        for i, part in enumerate(parts):
            if not part.strip():
                continue
            if i == 0 and not text.lstrip().startswith("##"):
                heading, body = "Overview", part
            else:
                heading, _, body = part.partition("\n")
            out.append((heading.strip(), body.strip()))
        return out

    def _doc_keywords(self, doc_id: str) -> set:
        info = self.docs.get(doc_id, {})
        words = set()
        for kw in info.get("keywords", []) + [info.get("domain", ""), info.get("title", "")]:
            words.update(_terms(kw.replace("-", " ")))
        return words

    def _module_bonus(self, doc_id: str, module_type: Optional[str]) -> float:
        if not module_type:
            return 0.0
        mapping = self.meta.get("module_type_mapping", {})
        mt = module_type.lower()
        for key, ids in mapping.items():
            if (key == mt or key in mt or mt in key) and doc_id in ids:
                return 1.0
        types = [t.lower() for t in self.docs.get(doc_id, {}).get("module_types", [])]
        return 0.5 if mt in types else 0.0

    def search(self, query: str, top_k: int = 3, module_type: Optional[str] = None) -> List[Passage]:
        q = set(_terms(query + " " + (module_type or "")))
        if not self.sections or not q:
            return []
        n = len(self.sections)
        df = {t: sum(1 for s in self.sections if t in s.tf) for t in q}
        scored = []
        for s in self.sections:
            lexical = sum((1 + math.log(s.tf[t])) * math.log(1 + n / df[t]) for t in q if t in s.tf)
            kw = len(q & self._doc_keywords(s.doc_id))
            if lexical == 0 and kw == 0:
                continue
            prio = _PRIORITY.get(self.docs[s.doc_id].get("priority", "MEDIUM"), 0.6)
            score = lexical + 2.0 * kw + 2.0 * self._module_bonus(s.doc_id, module_type) + prio
            scored.append((score, s))
        scored.sort(key=lambda x: x[0], reverse=True)
        out: List[Passage] = []
        seen_docs: Dict[str, int] = {}
        for score, s in scored:
            if seen_docs.get(s.doc_id, 0) >= 2:  # keep variety across documents
                continue
            seen_docs[s.doc_id] = seen_docs.get(s.doc_id, 0) + 1
            out.append(Passage(s.doc_id, s.title, s.heading, s.text[: self.max_chars], round(score, 3)))
            if len(out) >= top_k:
                break
        return out
