"""Measured static checks for generated C. Every number reported here is computed, not assumed."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List

_DECISION = re.compile(r"\b(if|for|while|case)\b|&&|\|\||\?")
_FUNC_DEF = re.compile(r"^[A-Za-z_][\w\s\*]*?\b([A-Za-z_]\w*)\s*\(([^;{}]*)\)\s*\{", re.M)
_BANNED = {
    "goto": (re.compile(r"\bgoto\b"), "MISRA C:2012 15.1 — goto"),
    "dynamic_memory": (re.compile(r"\b(malloc|calloc|realloc|free)\s*\("), "MISRA C:2012 21.3 — dynamic memory"),
    "stdio_in_driver": (re.compile(r"\b(printf|sprintf|scanf)\s*\("), "MISRA C:2012 21.6 — stdio"),
    "unbounded_string": (re.compile(r"\b(strcpy|strcat|sprintf|gets)\s*\("), "CERT STR07-C — unbounded string op"),
}


@dataclass
class Finding:
    file: str
    line: int
    rule: str
    severity: str
    message: str
    source: str = "forgemcu"


@dataclass
class FileMetrics:
    file: str
    lines: int
    code_lines: int
    comment_lines: int
    functions: int
    max_complexity: int
    avg_complexity: float


@dataclass
class AnalysisResult:
    files: List[FileMetrics] = field(default_factory=list)
    findings: List[Finding] = field(default_factory=list)
    cppcheck: str = "not_installed"

    def to_dict(self) -> Dict:
        return {"files": [asdict(f) for f in self.files], "findings": [asdict(f) for f in self.findings], "cppcheck": self.cppcheck}


def _strip_comments(code: str) -> str:
    code = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), code, flags=re.S)
    return re.sub(r"//[^\n]*", "", code)


def _function_bodies(code: str):
    for m in _FUNC_DEF.finditer(code):
        if m.group(1) in ("if", "for", "while", "switch"):
            continue
        depth, i = 0, m.end() - 1
        while i < len(code):
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            if depth == 0:
                break
            i += 1
        yield m.group(1), code.count("\n", 0, m.start()) + 1, code[m.end(): i]


def analyze_source(name: str, code: str) -> tuple[FileMetrics, List[Finding]]:
    lines = code.splitlines()
    comment_lines = sum(1 for l in lines if l.strip().startswith(("//", "/*", "*")))
    clean = _strip_comments(code)
    code_lines = sum(1 for l in clean.splitlines() if l.strip())
    findings: List[Finding] = []
    complexities = []
    for func, line, body in _function_bodies(clean):
        cc = 1 + len(_DECISION.findall(body))
        complexities.append(cc)
        if cc > 10:
            findings.append(Finding(name, line, "complexity", "medium", f"{func}() cyclomatic complexity {cc} > 10"))
        if re.search(rf"\b{re.escape(func)}\s*\(", body):
            findings.append(Finding(name, line, "MISRA C:2012 17.2", "high", f"{func}() is recursive"))
    for rule, (pattern, label) in _BANNED.items():
        for m in pattern.finditer(clean):
            findings.append(Finding(name, clean.count("\n", 0, m.start()) + 1, rule, "high" if rule != "stdio_in_driver" else "low", label))
    metrics = FileMetrics(
        file=name, lines=len(lines), code_lines=code_lines, comment_lines=comment_lines,
        functions=len(complexities), max_complexity=max(complexities, default=0),
        avg_complexity=round(sum(complexities) / len(complexities), 2) if complexities else 0.0,
    )
    return metrics, findings


def run_cppcheck(files: Dict[str, str]) -> tuple[str, List[Finding]]:
    exe = shutil.which("cppcheck")
    if not exe or not files:
        return ("not_installed" if not exe else "no_files"), []
    with tempfile.TemporaryDirectory() as tmp:
        for name, body in files.items():
            dest = Path(tmp) / Path(name).name
            dest.write_text(body, encoding="utf-8")
        proc = subprocess.run(
            [exe, "--enable=warning,style,portability", "--quiet", "--std=c99",
             "--template={file}|{line}|{severity}|{id}|{message}", tmp],
            capture_output=True, text=True, timeout=120,
        )
    findings = []
    for line in proc.stderr.splitlines():
        parts = line.split("|", 4)
        if len(parts) == 5:
            f, ln, sev, rid, msg = parts
            findings.append(Finding(Path(f).name, int(ln) if ln.isdigit() else 0, rid, sev, msg, source="cppcheck"))
    return "ran", findings


def analyze(files: Dict[str, str]) -> AnalysisResult:
    result = AnalysisResult()
    c_files = {n: b for n, b in files.items() if n.endswith((".c", ".h", ".ino", ".cpp"))}
    for name, body in c_files.items():
        metrics, findings = analyze_source(name, body)
        result.files.append(metrics)
        result.findings.extend(findings)
    result.cppcheck, extra = run_cppcheck({n: b for n, b in c_files.items() if n.endswith((".c", ".h"))})
    result.findings.extend(extra)
    return result


def score(result: AnalysisResult) -> int:
    penalty = {"high": 10, "error": 10, "medium": 4, "warning": 4, "low": 1, "style": 1, "portability": 2}
    return max(0, 100 - sum(penalty.get(f.severity, 2) for f in result.findings))
