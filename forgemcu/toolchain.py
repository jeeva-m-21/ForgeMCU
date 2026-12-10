"""Compiling generated code. Generated code is untrusted:
- target sources are compiled (`-c`, never linked or run);
- host unit tests are built, and only executed when settings.allow_test_execution is set,
  then with a timeout, CPU/memory/file-size rlimits, an empty environment and a temp cwd.
This is defence in depth, not a full sandbox: enable execution only on disposable hosts/containers.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .targets import TargetProfile

COMPILE_TIMEOUT_S = 60
TEST_TIMEOUT_S = 10


def find(executable: Optional[str]) -> Optional[str]:
    return shutil.which(executable) if executable else None


def compile_object(compiler: str, source: Path, include_dirs: Sequence[Path], out_dir: Path, extra_flags: Sequence[str] = ()) -> Dict:
    obj = out_dir / (source.stem + ".o")
    args = [compiler, *extra_flags, "-Wall", "-Wextra", "-c", str(source), "-o", str(obj)]
    for inc in include_dirs:
        args += ["-I", str(inc)]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "errors": "compilation timed out"}
    return {
        "status": "success" if proc.returncode == 0 else "failed",
        "output": str(obj) if proc.returncode == 0 else None,
        "warnings": proc.stderr if proc.returncode == 0 else "",
        "errors": proc.stderr if proc.returncode != 0 else "",
    }


def compile_for_target(target: TargetProfile, sources: List[Path], include_dirs: List[Path], out_dir: Path) -> Dict:
    compiler = find(target.cross_compiler)
    if not compiler:
        reason = (f"{target.cross_compiler} not installed" if target.cross_compiler
                  else f"no command-line toolchain configured for {target.framework}")
        return {"status": "skipped", "reason": reason, "compiler": target.cross_compiler, "modules": {}}
    out_dir.mkdir(parents=True, exist_ok=True)
    flags = list(target.cflags) + (["-ffreestanding"] if target.family != "generic" else [])
    modules = {src.stem: compile_object(compiler, src, include_dirs, out_dir, flags) for src in sources}
    ok = sum(1 for m in modules.values() if m["status"] == "success")
    status = "success" if ok == len(modules) else ("partial_success" if ok else "failed")
    return {"status": status, "compiler": compiler, "modules": modules}


def _limit_resources() -> None:  # runs in the child before exec (POSIX only)
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (TEST_TIMEOUT_S, TEST_TIMEOUT_S))
    resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))


def build_and_run_test(test_src: Path, module_sources: List[Path], include_dirs: List[Path], out_dir: Path, execute: bool) -> Dict:
    compiler = find("gcc") or find("clang") or find("cc")
    if not compiler:
        return {"passed": None, "status": "not_built", "error": "no host C compiler"}
    out_dir.mkdir(parents=True, exist_ok=True)
    exe = out_dir / f"{test_src.stem}{'.exe' if sys.platform == 'win32' else ''}"
    args = [compiler, "-std=c99", "-Wall", "-Wextra", "-x", "c", str(test_src), *map(str, module_sources), "-o", str(exe)]
    for inc in include_dirs:
        args += ["-I", str(inc)]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return {"passed": False, "status": "compile_timeout", "error": "test compilation timed out"}
    if proc.returncode != 0:
        return {"passed": False, "status": "compile_failed", "error": "test compilation failed", "compile_output": proc.stderr[-4000:]}
    if not execute:
        return {"passed": None, "status": "built_not_executed", "executable": exe.name,
                "note": "execution disabled (set FORGEMCU_ALLOW_TEST_EXECUTION=1 on an isolated host)"}
    with tempfile.TemporaryDirectory() as cwd:
        try:
            run = subprocess.run(
                [str(exe)], capture_output=True, text=True, timeout=TEST_TIMEOUT_S, cwd=cwd, env={},
                preexec_fn=_limit_resources if sys.platform != "win32" else None,
            )
        except subprocess.TimeoutExpired:
            return {"passed": False, "status": "timeout", "error": "test timed out"}
    return {"passed": run.returncode == 0, "status": "executed", "exit_code": run.returncode, "output": (run.stdout + run.stderr)[-4000:]}
