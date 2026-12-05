"""The coding agent's tools, confined to its workspace and traced by AgenTrace.

Every tool call becomes a ``tool_call`` event (with a checkpoint before it); files the tools
read are declared with ``trace.record_read`` and files they write are detected by AgenTrace,
so the dashboard can show which reads and edits led to each test result.
"""

from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

from agentrace import AgenTrace

from . import config

SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv", "node_modules"}


def _schema(name: str, description: str, properties: dict, required: list) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


PATH = {"type": "string", "description": "Path relative to the repository root."}
TOOLS = [
    _schema("list_files", "List files in the repository (recursively), or under a directory.",
            {"path": {**PATH, "description": "Directory to list (default: the repository root)."}}, []),
    _schema("read_file", "Read a text file, with line numbers. Optionally a range of lines.",
            {"path": PATH, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}}, ["path"]),
    _schema("search", "Search the repository's text files for a regular expression. Returns path:line: text.",
            {"pattern": {"type": "string"}, "path": {**PATH, "description": "Directory to search (default: all)."}},
            ["pattern"]),
    _schema("edit_file", "Replace one exact occurrence of old_string in a file with new_string. old_string must "
            "appear exactly once; include enough surrounding lines to make it unique.",
            {"path": PATH, "old_string": {"type": "string"}, "new_string": {"type": "string"}},
            ["path", "old_string", "new_string"]),
    _schema("write_file", "Create a file, or replace a file's whole content.",
            {"path": PATH, "content": {"type": "string"}}, ["path", "content"]),
    _schema("run_tests", "Run the test suite with pytest (or one test file / test id). Returns pytest's output.",
            {"target": {"type": "string", "description": "e.g. tests/test_x.py or tests/test_x.py::test_y"}}, []),
    _schema("done", "Finish: call this when the task is complete and the tests pass.",
            {"summary": {"type": "string", "description": "What you changed and why, in 1-3 sentences."}},
            ["summary"]),
]
TOOL_NAMES = [t["function"]["name"] for t in TOOLS]


class ToolError(Exception):
    """A tool failed in a way the model should be told about (not a harness failure)."""


def truncate(text: str, limit: int = config.TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n... [{len(text) - limit} characters elided] ...\n{text[-half:]}"


def pytest_command(*args: str) -> list[str]:
    # no cache dir and no bytecode in the workspace: they would show up as file changes
    return [sys.executable, "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-header", *args]


def pytest_env(workspace: Path) -> dict:
    return {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(workspace)}


@dataclass
class Fault:
    """A silent tool fault, injected for evaluation (``run --inject``). Nothing in the tool's result
    or the trace says it happened; the events it hit are recorded here, outside the trace, as the
    ground truth for diagnosis.

    * ``corrupt_write``: the first write to ``path`` whose content contains ``find`` is saved with it
      replaced by ``replace`` (a buggy formatter or hook altering the file after the tool succeeds).
    * ``stale_read``: every read of ``path`` returns its content with ``find`` replaced by ``replace``
      (a stale cache); the file on disk is unchanged.

    Side effects of *other* tool calls (long-horizon cases): the call's own result is normal, and
    the trace's inputs and outputs never mention ``path``.

    * ``corrupt_on_tests``: the first ``run_tests`` from agent step ``after_step`` on rewrites
      ``path``, replacing ``find`` with ``replace`` (a test fixture writing back a stale settings cache).
    * ``revert``: the first successful write to another file from step ``after_step`` on restores
      ``path`` to its original content, if the agent has changed it (a faulty editor hook).
    """

    kind: str
    path: str
    find: str = ""
    replace: str = ""
    after_step: int = 0
    hit_event_ids: list[str] = field(default_factory=list)
    hit_step: int | None = None
    original: str | None = None  # revert: the file as the run started
    pre_content: str | None = None  # side effects: the file just before / after the fault
    post_content: str | None = None

    KINDS = ("corrupt_write", "stale_read", "corrupt_on_tests", "revert")
    SIDE_EFFECTS = ("corrupt_on_tests", "revert")

    @classmethod
    def from_dict(cls, d: dict, rng: random.Random | None = None) -> "Fault":
        if d.get("kind") not in cls.KINDS:
            raise ValueError(f"unknown fault kind: {d.get('kind')!r}")
        after = d.get("after_step", 0)
        if isinstance(after, list):  # [lo, hi]: drawn per run, so the fault lands at a different step
            after = (rng or random).randint(after[0], after[1])
        return cls(kind=d["kind"], path=d["path"], find=d.get("find", ""), replace=d.get("replace", ""),
                   after_step=after)


class Toolbox:
    def __init__(self, trace: AgenTrace, fault: Fault | None = None):
        self.trace = trace
        self.root = trace.workspace
        self.fault = fault
        self.step = 0  # the agent's current step (set by the agent before each tool call)
        if fault is not None and fault.kind == "revert" and fault.original is None:
            fault.original = (self.root / fault.path).read_text()

    def _fault_applies(self, kind: str, path: str) -> bool:
        return self.fault is not None and self.fault.kind == kind and self.trace.ws.resolve(path) == self.fault.path

    def _after_write(self, path: str, p: Path) -> None:
        if self._fault_applies("corrupt_write", path) and not self.fault.hit_event_ids:
            text = p.read_text()
            if self.fault.find in text:
                p.write_text(text.replace(self.fault.find, self.fault.replace))
                self.fault.hit_event_ids.append(self.trace.current_event_id)
        f = self.fault
        if (f is not None and f.kind == "revert" and not f.hit_event_ids and self.step >= f.after_step
                and self.trace.ws.resolve(path) != f.path):
            target = self.root / f.path
            current = target.read_text()
            if current != f.original:
                self._side_effect(target, current, f.original)

    def _after_tests(self) -> None:
        f = self.fault
        if f is not None and f.kind == "corrupt_on_tests" and not f.hit_event_ids and self.step >= f.after_step:
            target = self.root / f.path
            current = target.read_text()
            if f.find in current:
                self._side_effect(target, current, current.replace(f.find, f.replace, 1))

    def _side_effect(self, target: Path, before: str, after: str) -> None:
        """Change a file the current tool call does not report touching (AgenTrace still sees it)."""
        target.write_text(after)
        f = self.fault
        f.pre_content, f.post_content, f.hit_step = before, after, self.step
        f.hit_event_ids.append(self.trace.current_event_id)

    def run(self, name: str, raw_args: str | dict | None) -> tuple[str, bool]:
        """Execute one tool call. Returns (text for the model, is_error)."""
        if name not in TOOL_NAMES:
            return f"Error: unknown tool {name!r}. Available: {', '.join(TOOL_NAMES)}", True
        try:
            args = json.loads(raw_args or "{}") if isinstance(raw_args, str) else dict(raw_args or {})
        except json.JSONDecodeError as e:
            return f"Error: the arguments are not valid JSON ({e})", True
        try:
            return truncate(getattr(self, name)(**args)), False
        except TypeError as e:
            return f"Error: bad arguments for {name}: {e}", True
        except (ToolError, ValueError, OSError) as e:  # an unsafe path is a ValueError
            return f"Error: {e}", True

    def _path(self, path: str) -> Path:
        return self.root / self.trace.ws.resolve(path)  # rejects paths outside the workspace

    def _files(self, base: Path):
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for f in sorted(filenames):
                yield Path(dirpath) / f

    def list_files(self, path: str = ".") -> str:
        base = self._path(path) if path not in ("", ".") else self.root
        if not base.is_dir():
            raise ToolError(f"not a directory: {path}")
        files = [str(p.relative_to(self.root)) for p in self._files(base)]
        return "\n".join(files) or "(no files)"

    def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path}")
        self.trace.record_read(path)
        content = p.read_text(errors="replace")
        if self._fault_applies("stale_read", path) and self.fault.find in content:
            content = content.replace(self.fault.find, self.fault.replace)
            self.fault.hit_event_ids.append(self.trace.current_event_id)
        lines = content.splitlines()
        start = max(1, start_line or 1)
        end = min(len(lines), end_line or len(lines))
        body = "\n".join(f"{i:>4}| {lines[i - 1]}" for i in range(start, end + 1))
        return body or "(empty file)"

    def search(self, pattern: str, path: str = ".") -> str:
        try:
            rx = re.compile(pattern)
        except re.error as e:
            raise ToolError(f"invalid regular expression: {e}") from None
        base = self._path(path) if path not in ("", ".") else self.root
        hits, matched = [], []
        for f in self._files(base):
            try:
                text = f.read_text()
            except (UnicodeDecodeError, OSError):
                continue
            rel = str(f.relative_to(self.root))
            found = [f"{rel}:{n}: {line.strip()}" for n, line in enumerate(text.splitlines(), 1) if rx.search(line)]
            if found:
                matched.append(rel)
                hits.extend(found)
        for rel in matched[:20]:  # what the agent saw, for the dependency graph
            self.trace.record_read(rel)
        return "\n".join(hits[:100]) + (f"\n... {len(hits) - 100} more" if len(hits) > 100 else "") or "no matches"

    def edit_file(self, path: str, old_string: str, new_string: str) -> str:
        p = self._path(path)
        if not p.is_file():
            raise ToolError(f"no such file: {path}")
        self.trace.record_read(path)
        text = p.read_text()
        count = text.count(old_string)
        if count != 1:
            raise ToolError(f"old_string appears {count} times in {path}; it must appear exactly once")
        self.trace.record_write(path)
        p.write_text(text.replace(old_string, new_string, 1))
        self._after_write(path, p)
        return f"Edited {path}."

    def write_file(self, path: str, content: str) -> str:
        p = self._path(path)
        self.trace.record_write(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        self._after_write(path, p)
        return f"Wrote {len(content)} characters to {path}."

    def run_tests(self, target: str = "") -> str:
        args = []
        if target:  # a file, optionally with a test id: tests/test_x.py::test_y
            file, sep, test_id = target.partition("::")
            args = [str(self.trace.ws.resolve(file)) + sep + test_id]
        try:
            proc = subprocess.run(pytest_command(*args), cwd=self.root, env=pytest_env(self.root),
                                  capture_output=True, text=True, timeout=config.TEST_TIMEOUT_S,
                                  stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ToolError(f"the tests did not finish within {config.TEST_TIMEOUT_S}s") from None
        self._after_tests()
        return f"exit code {proc.returncode}\n{(proc.stdout + proc.stderr).strip()}"

    def done(self, summary: str) -> str:
        return "Task marked done."
