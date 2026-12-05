"""Coding tasks: a small repository, a prompt, and hidden acceptance tests.

    tasks/<name>/task.md       what the agent is asked to do (its prompt)
    tasks/<name>/repo/         the repository the agent works in (copied fresh for every run)
    tasks/<name>/acceptance/   tests the agent never sees, run when it finishes
    tasks/<name>/tickets.md    optional: "## " sections handed to the agent one at a time, each after
                               it calls done on the previous one (a long session over a ticket queue)
    tasks/<name>/task.json     optional evaluation metadata: {"category": ..., "requirement":
                               {"path", "must_contain"} (what a correct fix contains), "fault": {...}
                               (a tool fault to inject with `run --inject`, see tools.Fault)}

The acceptance tests are the "expected behaviour": when they fail, the dashboard's
"What led here" shows which edits produced the code that failed them.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .tools import pytest_command, pytest_env


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    repo: Path
    acceptance: Path | None
    meta: dict = field(default_factory=dict)
    tickets: tuple[str, ...] = ()

    @property
    def title(self) -> str:
        return self.prompt.strip().splitlines()[0].lstrip("# ").strip()


def list_tasks() -> list[Task]:
    return [load_task(p.name) for p in sorted(config.TASKS_DIR.iterdir()) if (p / "task.md").is_file()]


def load_task(name: str) -> Task:
    base = config.TASKS_DIR / name
    if not (base / "task.md").is_file():
        available = ", ".join(t.name for t in list_tasks())
        raise SystemExit(f"no task named {name!r}; available: {available}")
    acceptance = base / "acceptance"
    meta = json.loads((base / "task.json").read_text()) if (base / "task.json").is_file() else {}
    tickets = ()
    if (base / "tickets.md").is_file():
        tickets = tuple("## " + t.strip() for t in re.split(r"^## ", (base / "tickets.md").read_text(), flags=re.M)[1:])
    return Task(name=name, prompt=(base / "task.md").read_text(), repo=base / "repo",
                acceptance=acceptance if acceptance.is_dir() else None, meta=meta, tickets=tickets)


def new_workspace(task: Task) -> Path:
    """A fresh copy of the task's repository. The name has the pid, so parallel runs never collide."""
    stamp = f"{task.name}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}"
    target, n = config.RUNS_DIR / stamp, 1
    while target.exists():
        n += 1
        target = config.RUNS_DIR / f"{stamp}~{n}"
    shutil.copytree(task.repo, target)
    return target


def _pytest(workspace: Path, *targets: str) -> tuple[bool, str, int, int]:
    proc = subprocess.run(pytest_command(*targets), cwd=workspace, env=pytest_env(workspace), capture_output=True,
                          text=True, timeout=config.TEST_TIMEOUT_S, stdin=subprocess.DEVNULL)
    out = (proc.stdout + proc.stderr).strip()
    summary = out.splitlines()[-1] if out else ""
    counts = {word: int(n) for n, word in re.findall(r"(\d+) (passed|failed|errors?)", summary)}
    failed = counts.get("failed", 0) + counts.get("error", 0) + counts.get("errors", 0)
    return proc.returncode == 0, out, counts.get("passed", 0), failed


def check(task: Task | None, workspace: Path) -> dict:
    """The repository's own tests plus the task's hidden acceptance tests, run against the workspace.
    The acceptance tests run from a temporary copy outside the workspace, so the agent's files
    are never touched by the check."""
    result: dict = {}
    if (workspace / "tests").is_dir():
        ok, out, passed, failed = _pytest(workspace, "tests")
        result["repo_tests"] = {"passed": passed, "failed": failed, "ok": ok, "output": out[-3000:]}
    if task is not None and task.acceptance is not None:
        with tempfile.TemporaryDirectory(prefix="acceptance-") as tmp:
            shutil.copytree(task.acceptance, Path(tmp) / "acceptance")
            ok, out, passed, failed = _pytest(workspace, str(Path(tmp) / "acceptance"))
        result["acceptance_tests"] = {"passed": passed, "failed": failed, "ok": ok,
                                      "output": out.replace(tmp, "<acceptance>")[-3000:]}
    result["passed"] = all(v["ok"] for v in result.values() if isinstance(v, dict)) and bool(result)
    return result
