"""Tracking RC channel pulses (microseconds) while the person moves the sticks."""
from __future__ import annotations

from .core import FAIL, PASS

STICK_SPAN_US = 600     # a full stick sweep is ~1000 us; 600 allows low rates
SWITCH_STEP_US = 300    # CH5/CH6 buttons jump between two far-apart values


class ChannelTracker:
    def __init__(self, channels):
        """channels: list of (key, label, kind) where kind is 'stick' or 'switch'."""
        self.channels = list(channels)
        self.lo = {k: None for k, _, _ in self.channels}
        self.hi = {k: None for k, _, _ in self.channels}
        self.now = {k: None for k, _, _ in self.channels}

    def feed(self, values: dict):
        for k, _, _ in self.channels:
            v = values.get(k)
            if v is None or v <= 0:
                continue
            self.now[k] = v
            self.lo[k] = v if self.lo[k] is None else min(self.lo[k], v)
            self.hi[k] = v if self.hi[k] is None else max(self.hi[k], v)

    def span(self, key):
        return 0 if self.lo[key] is None else self.hi[key] - self.lo[key]

    def ok(self, key) -> bool:
        kind = next(kd for k, _, kd in self.channels if k == key)
        return self.span(key) >= (STICK_SPAN_US if kind == "stick" else SWITCH_STEP_US)

    def all_ok(self) -> bool:
        return all(self.ok(k) for k, _, _ in self.channels)

    def live(self):
        return [{"label": label, "now": self.now[k], "lo": self.lo[k], "hi": self.hi[k],
                 "min": 900, "max": 2100, "ok": self.ok(k)} for k, label, _ in self.channels]

    def result(self, key, what_to_check: str):
        kind = next(kd for k, _, kd in self.channels if k == key)
        if self.lo[key] is None:
            return FAIL, "no value received", [what_to_check]
        if self.ok(key):
            return PASS, f"{self.lo[key]}-{self.hi[key]} us", []
        if self.span(key) < 20:
            detail = f"stayed at {self.now[key]} us"
        else:
            detail = f"moved only {self.lo[key]}-{self.hi[key]} us"
        hint = ("Move the stick to both ends." if kind == "stick"
                else "Press the button (it toggles the channel between two values).")
        return FAIL, detail, [hint, what_to_check]
