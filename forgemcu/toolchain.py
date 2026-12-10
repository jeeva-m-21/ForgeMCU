"""Compiling generated code. Generated code is untrusted:
- target sources are compiled (`-c`, never linked or run);
- host unit tests are built, and only executed when settings.allow_test_execution is set.
  Execution sandbox:
    docker  – statically linked binary run in a throwaway container: no network, read-only FS,
              non-root, all capabilities dropped, memory/CPU/PID limits (default; recommended)
    rlimit  – host process with timeout, CPU/memory/file-size rlimits, empty env, temp cwd
              (defence in depth only; use on disposable machines)
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .targets import TargetProfile

COMPILE_TIMEOUT_S = 60
TEST_TIMEOUT_S = 10
SANDBOX_IMAGE = "busybox:stable"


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


def _run_in_docker(exe: Path) -> Dict:
    docker = find("docker")
    if not docker:
        return {"passed": None, "status": "sandbox_unavailable", "error": "docker not installed"}
    name = f"forgemcu-test-{uuid.uuid4().hex[:12]}"
    args = [
        docker, "run", "--rm", "--init", "--name", name, "--network", "none", "--read-only", "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges", "--user", "65534:65534", "--memory", "128m",
        "--cpus", "0.5", "--pids-limit", "32", "--tmpfs", "/tmp:size=4m",
        "-v", f"{exe.parent.resolve()}:/t:ro", SANDBOX_IMAGE,
        "timeout", "-s", "KILL", str(TEST_TIMEOUT_S), f"/t/{exe.name}",
    ]
    try:
        run = subprocess.run(args, capture_output=True, text=True, timeout=TEST_TIMEOUT_S + 30)
    except subprocess.TimeoutExpired:
        subprocess.run([docker, "kill", name], capture_output=True)  # the client timing out does not stop the container
        return {"passed": False, "status": "timeout", "error": "test timed out (docker sandbox)"}
    if run.returncode == 137:  # killed by the in-container timeout
        return {"passed": False, "status": "timeout", "error": f"test exceeded {TEST_TIMEOUT_S}s (docker sandbox)"}
    if run.returncode in (125, 126, 127):  # docker itself failed (daemon, image, exec), not the test
        return {"passed": None, "status": "sandbox_unavailable", "error": run.stderr[-500:]}
    return {"passed": run.returncode == 0, "status": "executed", "sandbox": "docker", "exit_code": run.returncode,
            "output": (run.stdout + run.stderr)[-4000:]}


def build_and_run_test(test_src: Path, module_sources: List[Path], include_dirs: List[Path], out_dir: Path, execute: bool,
                       sandbox: str = "docker") -> Dict:
    compiler = find("gcc") or find("clang") or find("cc")
    if not compiler:
        return {"passed": None, "status": "not_built", "error": "no host C compiler"}
    out_dir.mkdir(parents=True, exist_ok=True)
    exe = out_dir / f"{test_src.stem}{'.exe' if sys.platform == 'win32' else ''}"
    static = ["-static"] if execute and sandbox == "docker" else []
    args = [compiler, "-std=c99", "-Wall", "-Wextra", *static, "-x", "c", str(test_src), *map(str, module_sources), "-x", "none", "-o", str(exe)]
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
    if sandbox == "docker":
        return _run_in_docker(exe)
    with tempfile.TemporaryDirectory() as cwd:
        try:
            run = subprocess.run(
                [str(exe)], capture_output=True, text=True, timeout=TEST_TIMEOUT_S, cwd=cwd, env={},
                preexec_fn=_limit_resources if sys.platform != "win32" else None,
            )
        except subprocess.TimeoutExpired:
            return {"passed": False, "status": "timeout", "error": "test timed out"}
    return {"passed": run.returncode == 0, "status": "executed", "sandbox": "rlimit", "exit_code": run.returncode,
            "output": (run.stdout + run.stderr)[-4000:]}
