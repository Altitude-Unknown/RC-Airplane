"""Shared pieces of the ASCEND Board Test app: checks, the UI bridge and the log.

A board test is a plain function that runs in a worker thread. It reports
through a `Ui` object: it sets each check's result, shows instructions with
buttons, and updates a live panel (stick bars, button tiles, ...). The Tk
window drains the Ui's event queue on the main thread, so a test never
touches Tk directly.
"""
from __future__ import annotations

import csv
import os
import queue
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

PASS, FAIL, WARN, SKIP, PENDING, RUNNING = "PASS", "FAIL", "WARN", "SKIP", "PENDING", "RUNNING"


@dataclass
class Check:
    id: str
    name: str
    status: str = PENDING
    detail: str = ""
    fixes: list[str] = field(default_factory=list)


class Stopped(Exception):
    """The person pressed Stop (or closed the window)."""


class Ui:
    """Thread-safe bridge between a test (worker thread) and the window."""

    def __init__(self, checks: list[Check]):
        self.checks = {c.id: c for c in checks}
        self.order = [c.id for c in checks]
        self.events: queue.Queue = queue.Queue()
        self._choices: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self.board_id = ""
        self.board_note = ""

    # -- called by the test ------------------------------------------------
    def set(self, check_id: str, status: str, detail: str = "", fixes=()):
        c = self.checks[check_id]
        c.status, c.detail, c.fixes = status, detail, list(fixes)
        self.events.put(("check", check_id))

    def running(self, check_id: str, detail: str = ""):
        self.set(check_id, RUNNING, detail)

    def show(self, title: str, text: str, buttons=()):
        """Show an instruction. Buttons are answered with choice() or poll()."""
        self._drain_choices()
        self.events.put(("prompt", title, text, list(buttons)))

    def live(self, kind: str, data):
        self.events.put(("live", kind, data))

    def identify(self, board_id: str, note: str = ""):
        self.board_id, self.board_note = board_id, note
        self.events.put(("board", board_id, note))

    def log(self, text: str):
        self.events.put(("log", text))

    def poll(self):
        """The button pressed since the last show()/poll(), or None."""
        self.check_stop()
        try:
            return self._choices.get_nowait()
        except queue.Empty:
            return None

    def choice(self, timeout: float | None = None):
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            self.check_stop()
            try:
                return self._choices.get(timeout=0.1)
            except queue.Empty:
                if end is not None and time.monotonic() >= end:
                    return None

    def ask(self, title: str, text: str, buttons=("Yes", "No")):
        self.show(title, text, buttons)
        return self.choice()

    def sleep(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.check_stop()
            time.sleep(min(0.05, max(0.0, end - time.monotonic())))

    def check_stop(self):
        if self._stop.is_set():
            raise Stopped()

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    # -- called by the window ------------------------------------------------
    def press(self, label: str):
        self._choices.put(label)

    def stop(self):
        self._stop.set()

    def _drain_choices(self):
        while True:
            try:
                self._choices.get_nowait()
            except queue.Empty:
                return

    # -- results -----------------------------------------------------------
    def results(self) -> list[Check]:
        return [self.checks[i] for i in self.order]

    def skip_pending(self, why: str = "not tested"):
        for c in self.results():
            if c.status in (PENDING, RUNNING):
                self.set(c.id, SKIP, why)


def overall(checks: list[Check]) -> str:
    statuses = {c.status for c in checks}
    if FAIL in statuses:
        return FAIL
    if WARN in statuses or SKIP in statuses or PENDING in statuses:
        return "INCOMPLETE" if (SKIP in statuses or PENDING in statuses) else WARN
    return PASS


# ---------------------------------------------------------------------------
# Results log: one CSV per board type, one row per run.
# ---------------------------------------------------------------------------

def data_dir() -> Path:
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    elif os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home()))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    path = base / "ASCEND Board Test"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_path(board_key: str) -> Path:
    return data_dir() / f"{board_key}_results.csv"


def log_run(board_key: str, board_id: str, checks: list[Check], note: str = "", directory: Path | None = None):
    path = (directory or data_dir()) / f"{board_key}_results.csv"
    columns = ["time", "board", "result"] + [c.id for c in checks] + ["note", "problems"]
    rows = []
    if path.exists():
        with path.open(newline="") as f:
            reader = csv.DictReader(f)
            old_columns = reader.fieldnames or []
            rows = list(reader)
        if old_columns != columns:
            columns = list(dict.fromkeys(old_columns + columns))
    problems = "; ".join(f"{c.name}: {c.detail}" for c in checks if c.status in (FAIL, WARN))
    row = {"time": time.strftime("%Y-%m-%d %H:%M"), "board": board_id, "result": overall(checks),
           "note": note, "problems": problems}
    row.update({c.id: c.status for c in checks})
    rows.append(row)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path


def read_history(board_key: str, directory: Path | None = None) -> list[dict]:
    """Latest run per board, oldest first, each with a 'runs' count."""
    path = (directory or data_dir()) / f"{board_key}_results.csv"
    if not path.exists():
        return []
    latest, runs = {}, {}
    with path.open(newline="") as f:
        for row in csv.DictReader(f):
            key = row.get("board") or "?"
            latest[key] = row
            runs[key] = runs.get(key, 0) + 1
    out = []
    for key, row in latest.items():
        row = dict(row)
        row["runs"] = runs[key]
        out.append(row)
    return sorted(out, key=lambda r: r.get("time", ""))


def report_text(title: str, board_id: str, checks: list[Check], note: str = "") -> str:
    lines = [title, f"Board: {board_id or 'unknown'}", f"Tested: {time.strftime('%Y-%m-%d %H:%M')}",
             f"Result: {overall(checks)}"]
    if note:
        lines.append(note)
    lines.append("")
    for c in checks:
        lines.append(f"[{c.status:<4}] {c.name}" + (f": {c.detail}" if c.detail else ""))
    fixes = [(c.name, f) for c in checks if c.status in (FAIL, WARN) for f in c.fixes]
    if fixes:
        lines += ["", "What to fix:"]
        lines += [f"  - {name}: {fix}" for name, fix in fixes]
    return "\n".join(lines) + "\n"
