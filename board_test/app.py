"""ASCEND Board Test: one app to check every ASCEND board on the bench.

Pick the board (or just plug it in), follow the instructions, and read the
pass/fail list. Every run is saved, so a batch of boards can be tracked.
"""
from __future__ import annotations

import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, ttk

from . import devices
from . import fc_board, rx_board, tx_board, yellowstone_board
from .core import FAIL, PASS, PENDING, RUNNING, SKIP, WARN, Stopped, Ui, log_run, overall, read_history, \
    report_text

APP_TITLE = "ASCEND Board Test"

BOARDS = [tx_board, rx_board, fc_board, yellowstone_board]
COMING = ["ASCEND Logger", "Telemetry PCB", "Cutdown", "SHERPA"]

COLORS = {PASS: "#1f8f3a", FAIL: "#c62828", WARN: "#b26a00", SKIP: "#757575", PENDING: "#9e9e9e",
          RUNNING: "#1565c0"}
MARKS = {PASS: "✓ PASS", FAIL: "✗ FAIL", WARN: "! WARN", SKIP: "– SKIP", PENDING: "",
         RUNNING: "…"}
RESULT_TEXT = {PASS: "PASSED", FAIL: "FAILED", WARN: "PASSED WITH WARNINGS", "INCOMPLETE": "INCOMPLETE"}


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        from . import VERSION
        root.title(f"{APP_TITLE} {VERSION}")
        self._install_icon()
        root.geometry("1180x760")
        root.minsize(980, 640)
        self.board = None          # selected board module
        self.ui: Ui | None = None
        self.thread: threading.Thread | None = None
        self.finished = False
        self.wait_unplug = False
        self.auto = tk.BooleanVar(value=True)
        self.checklist_vars: list[tk.BooleanVar] = []
        self._build()
        self._show_idle()
        root.protocol("WM_DELETE_WINDOW", self._close)
        root.after(100, self._tick)
        root.after(700, self._watch_usb)

    def _install_icon(self):
        import sys
        from pathlib import Path
        base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        try:
            self._icon = tk.PhotoImage(file=str(base / "assets" / "app_icons" / "ascend_board_test.png"))
            self.root.iconphoto(True, self._icon)
        except Exception:
            pass  # an icon is nice to have; never stop the app over it

    # ------------------------------------------------------------------ layout
    def _build(self):
        style = ttk.Style()
        style.configure("Title.TLabel", font=("Helvetica", 20, "bold"))
        style.configure("Big.TLabel", font=("Helvetica", 15))
        style.configure("Board.TButton", font=("Helvetica", 13), padding=(10, 6))
        style.configure("Treeview", rowheight=24, font=("Helvetica", 12))

        top = ttk.Frame(self.root, padding=(12, 10))
        top.pack(fill="x")
        ttk.Label(top, text=APP_TITLE, style="Title.TLabel").pack(side="left")
        ttk.Checkbutton(top, text="Start when a board is plugged in", variable=self.auto).pack(side="right")

        picker = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        picker.pack(fill="x")
        self.board_buttons = {}
        for b in BOARDS:
            btn = ttk.Button(picker, text=b.TITLE, style="Board.TButton", command=lambda m=b: self.select(m))
            btn.pack(side="left", padx=(0, 6))
            self.board_buttons[b.KEY] = btn
        for name in COMING:
            ttk.Button(picker, text=name, style="Board.TButton", state="disabled").pack(side="left", padx=(0, 6))

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        left = ttk.Frame(body, padding=(0, 0, 10, 0))
        body.add(left, weight=3)
        self.prompt_title = ttk.Label(left, text="", style="Title.TLabel")
        self.prompt_title.pack(anchor="w")
        self.prompt_text = ttk.Label(left, text="", style="Big.TLabel", wraplength=600, justify="left")
        self.prompt_text.pack(anchor="w", pady=(6, 10), fill="x")
        self.live_frame = ttk.Frame(left)
        self.live_frame.pack(fill="both", expand=True)
        self.button_row = ttk.Frame(left)
        self.button_row.pack(anchor="w", pady=(8, 0))
        left.bind("<Configure>", lambda e: self.prompt_text.configure(wraplength=max(300, e.width - 20)))

        right = ttk.Frame(body)
        body.add(right, weight=2)
        self.board_label = ttk.Label(right, text="", font=("Helvetica", 13, "bold"))
        self.board_label.pack(anchor="w")
        cols = ("status", "detail")
        self.tree = ttk.Treeview(right, columns=cols, show="tree headings", selectmode="browse")
        self.tree.heading("#0", text="Check")
        self.tree.heading("status", text="Result")
        self.tree.heading("detail", text="Detail")
        self.tree.column("#0", width=250)
        self.tree.column("status", width=80, anchor="center")
        self.tree.column("detail", width=260)
        for status, color in COLORS.items():
            self.tree.tag_configure(status, foreground=color)
        self.tree.pack(fill="both", expand=True, pady=(4, 6))
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_selected_fixes())
        ttk.Label(right, text="What to fix", font=("Helvetica", 13, "bold")).pack(anchor="w")
        self.fixes = tk.Text(right, height=9, wrap="word", font=("Helvetica", 12), relief="flat",
                             background=self.root.cget("background"))
        self.fixes.pack(fill="x")
        self.fixes.configure(state="disabled")

        bottom = ttk.Frame(self.root, padding=(12, 0, 12, 10))
        bottom.pack(fill="x")
        self.result_label = ttk.Label(bottom, text="", font=("Helvetica", 15, "bold"))
        self.result_label.pack(side="left")
        ttk.Button(bottom, text="History", command=self.history).pack(side="right")
        self.save_btn = ttk.Button(bottom, text="Save report", command=self.save_report, state="disabled")
        self.save_btn.pack(side="right", padx=6)
        self.stop_btn = ttk.Button(bottom, text="Stop test", command=self.stop, state="disabled")
        self.stop_btn.pack(side="right")
        self.start_btn = ttk.Button(bottom, text="Start test", command=self.start, state="disabled")
        self.start_btn.pack(side="right", padx=6)

    # ------------------------------------------------------------------ states
    def _show_idle(self):
        if self.board is None:
            self._prompt("Choose a board", "Pick the board you are testing, or plug one in by USB and the app "
                                           "will recognize it.\n\nTransmitter: plug in the M0 USB port (9) while "
                                           "holding Bind (6) + Aileron Right Trim (11).\nReceiver: plug in its "
                                           "USB port.\nFlight controller: plug in the STM32 USB-C port.", ())
        else:
            self._prompt(self.board.TITLE, "Plug the board in to start, or press Start test.", ())

    def select(self, board):
        if self.running:
            return
        self.board = board
        for key, btn in self.board_buttons.items():
            btn.state(["pressed"] if key == board.KEY else ["!pressed"])
        self.start_btn.state(["!disabled"])
        self._fill_tree(board.make_checks())
        self.board_label.configure(text=board.TITLE)
        self.result_label.configure(text="")
        self._set_fixes("")
        self._show_idle()

    @property
    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        if self.board is None or self.running:
            return
        checks = self.board.make_checks()
        self.ui = Ui(checks)
        self.finished = False
        self._fill_tree(checks)
        self.result_label.configure(text="Testing ...", foreground="#1565c0")
        self.board_label.configure(text=self.board.TITLE)
        self._set_fixes("")
        self.save_btn.state(["disabled"])
        self.start_btn.state(["disabled"])
        self.stop_btn.state(["!disabled"])
        for btn in self.board_buttons.values():
            btn.state(["disabled"])
        board, ui = self.board, self.ui

        def work():
            try:
                board.run_safely(ui)
            except Stopped:
                ui.log("Stopped.")
            except Exception as exc:
                ui.log(f"The test hit an error: {exc}")
                ui.log(traceback.format_exc())
            finally:
                ui.skip_pending("not reached")

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def stop(self):
        if self.ui:
            self.ui.stop()

    def _finish(self):
        ui = self.ui
        self.finished = True
        self.wait_unplug = True
        checks = ui.results()
        result = overall(checks)
        color = {PASS: COLORS[PASS], FAIL: COLORS[FAIL]}.get(result, COLORS[WARN])
        self.result_label.configure(text=f"Board {ui.board_id or '?'}: {RESULT_TEXT.get(result, result)}",
                                    foreground=color)
        self._clear_live()
        failed = [c for c in checks if c.status in (FAIL, WARN)]
        if result == PASS:
            text = "Every check passed. Unplug this board and plug in the next one."
        elif failed:
            text = f"{len(failed)} check(s) need attention. See What to fix on the right."
        else:
            text = "No failures, but some checks were skipped. Run the test again to finish them."
        self._prompt("Test finished", text, ())
        self._set_fixes(self._all_fixes(checks))
        if all(c.status in (SKIP, PENDING) for c in checks):
            # Nothing was tested (e.g. stopped while waiting for Config Mode): keep the history clean.
            ui.log("Nothing was tested, so this run was not saved.")
        else:
            try:
                path = log_run(self.board.KEY, ui.board_id or "unknown", checks, ui.board_note)
                ui.log(f"Saved to {path}")
            except OSError as exc:
                ui.log(f"Could not save the result: {exc}")
        self.save_btn.state(["!disabled"])
        self.start_btn.state(["!disabled"])
        self.stop_btn.state(["disabled"])
        for btn in self.board_buttons.values():
            btn.state(["!disabled"])

    # ------------------------------------------------------------------ events
    def _tick(self):
        ui = self.ui
        if ui is not None:
            for _ in range(200):
                try:
                    event = ui.events.get_nowait()
                except Exception:
                    break
                self._handle(event)
            if not self.running and self.thread is not None and not self.finished:
                self._finish()
        self.root.after(50, self._tick)

    def _handle(self, event):
        kind = event[0]
        if kind == "check":
            self._update_row(self.ui.checks[event[1]])
        elif kind == "prompt":
            self._prompt(event[1], event[2], event[3])
        elif kind == "live":
            self._live(event[1], event[2])
        elif kind == "board":
            self.board_label.configure(text=f"{self.board.TITLE}   •   Board {event[1] or '?'}")
        elif kind == "log":
            print(event[1])

    def _watch_usb(self):
        if not self.running:
            try:
                found = devices.detect_board()
            except Exception:
                found = None
            if self.wait_unplug:
                if found is None:
                    self.wait_unplug = False
                    if self.finished:
                        self._show_idle()
            elif found and self.auto.get():
                module = next((b for b in BOARDS if b.KEY == found), None)
                if module is not None and (self.board is None or self.board is module
                                           or (found == "rx" and self.board is fc_board)):
                    if self.board is None:
                        self.select(module)
                    self.start()
        self.root.after(1000, self._watch_usb)

    # ------------------------------------------------------------------ widgets
    def _prompt(self, title, text, buttons):
        self.prompt_title.configure(text=title)
        self.prompt_text.configure(text=text)
        for w in self.button_row.winfo_children():
            w.destroy()
        for label in buttons:
            ttk.Button(self.button_row, text=label, style="Board.TButton",
                       command=lambda l=label: self._press(l)).pack(side="left", padx=(0, 8))

    def _press(self, label):
        if not self.ui:
            return
        if self.checklist_vars:
            marked = [i for i, v in enumerate(self.checklist_vars) if v.get()]
            self.ui.press({"button": label, "marked": marked})
        else:
            self.ui.press(label)

    def _clear_live(self):
        for w in self.live_frame.winfo_children():
            w.destroy()
        self.checklist_vars = []
        self._live_kind = None

    def _live(self, kind, data):
        if kind == "clear":
            self._clear_live()
            return
        if getattr(self, "_live_kind", None) != kind:
            self._clear_live()
            self._live_kind = kind
            if kind == "sticks":
                self._bars = tk.Canvas(self.live_frame, height=60 * len(data), highlightthickness=0,
                                       background=self.root.cget("background"))
                self._bars.pack(fill="x")
            elif kind == "buttons":
                self._tiles = []
                grid = ttk.Frame(self.live_frame)
                grid.pack(anchor="w")
                for i, item in enumerate(data):
                    tile = tk.Label(grid, text=item["label"], width=22, height=2, font=("Helvetica", 13),
                                    relief="ridge", borderwidth=2)
                    tile.grid(row=i // 3, column=i % 3, padx=4, pady=4)
                    self._tiles.append(tile)
            elif kind == "checklist":
                for label in data:
                    var = tk.BooleanVar(value=False)
                    ttk.Checkbutton(self.live_frame, text=label, variable=var).pack(anchor="w", pady=3)
                    self.checklist_vars.append(var)
                return
            elif kind == "text":
                self._live_text = ttk.Label(self.live_frame, text="", font=("Helvetica", 18, "bold"))
                self._live_text.pack(anchor="w", pady=10)
        if kind == "sticks":
            self._draw_bars(data)
        elif kind == "buttons":
            colors = {"idle": ("#eeeeee", "#333333"), "pressed": ("#fff176", "#333333"),
                      "done": ("#43a047", "white"), "stuck": ("#e53935", "white")}
            for tile, item in zip(self._tiles, data):
                bg, fg = colors.get(item["state"], colors["idle"])
                tile.configure(background=bg, foreground=fg)
        elif kind == "text":
            self._live_text.configure(text=data)

    def _draw_bars(self, rows):
        c = self._bars
        c.delete("all")
        width = max(300, c.winfo_width() - 20)
        x0 = 10
        for i, r in enumerate(rows):
            y = 8 + i * 60
            lo_v, hi_v = r.get("min", 0), r.get("max", 1023)

            def px(v):
                return x0 + (min(max(v, lo_v), hi_v) - lo_v) / max(1, hi_v - lo_v) * width

            c.create_text(x0, y, text=r["label"], anchor="nw", font=("Helvetica", 12))
            ty = y + 20
            c.create_rectangle(x0, ty, x0 + width, ty + 18, outline="#999999", fill="#f2f2f2")
            if r.get("lo") is not None:
                c.create_rectangle(px(r["lo"]), ty, px(r["hi"]), ty + 18, outline="",
                                   fill="#81c784" if r.get("ok") else "#90caf9")
            if r.get("now") is not None:
                c.create_line(px(r["now"]), ty - 3, px(r["now"]), ty + 21, width=3, fill="#0d47a1")
                c.create_text(x0 + width, y, text=f"{r['now']}", anchor="ne", font=("Helvetica", 12))

    def _fill_tree(self, checks):
        self.tree.delete(*self.tree.get_children())
        for c in checks:
            self.tree.insert("", "end", iid=c.id, text=c.name, values=(MARKS[c.status], c.detail),
                             tags=(c.status,))

    def _update_row(self, c):
        if self.tree.exists(c.id):
            self.tree.item(c.id, values=(MARKS[c.status], c.detail), tags=(c.status,))
            if c.status == RUNNING:
                self.tree.see(c.id)

    def _all_fixes(self, checks):
        lines = []
        for c in checks:
            if c.status in (FAIL, WARN):
                lines.append(f"{c.name}: {c.detail}")
                lines += [f"   • {f}" for f in c.fixes]
        return "\n".join(lines) if lines else "Nothing to fix."

    def _show_selected_fixes(self):
        if not self.ui:
            return
        sel = self.tree.selection()
        if not sel:
            return
        c = self.ui.checks.get(sel[0])
        if c is None:
            return
        text = f"{c.name}: {MARKS[c.status] or c.status} {c.detail}"
        if c.fixes:
            text += "\n" + "\n".join(f"   • {f}" for f in c.fixes)
        self._set_fixes(text)

    def _set_fixes(self, text):
        self.fixes.configure(state="normal")
        self.fixes.delete("1.0", "end")
        self.fixes.insert("1.0", text)
        self.fixes.configure(state="disabled")

    # ------------------------------------------------------------------ reports
    def save_report(self):
        if not self.ui:
            return
        default = f"{self.board.KEY}-{self.ui.board_id or 'board'}-{time.strftime('%Y%m%d-%H%M')}.txt"
        path = filedialog.asksaveasfilename(defaultextension=".txt", initialfile=default)
        if path:
            with open(path, "w") as f:
                f.write(report_text(f"{APP_TITLE}: {self.board.TITLE}", self.ui.board_id, self.ui.results(),
                                    self.ui.board_note))

    def history(self):
        win = tk.Toplevel(self.root)
        win.title(f"{APP_TITLE}: history")
        win.geometry("900x420")
        notebook = ttk.Notebook(win)
        notebook.pack(fill="both", expand=True, padx=8, pady=8)
        for b in BOARDS:
            frame = ttk.Frame(notebook)
            notebook.add(frame, text=b.TITLE)
            rows = read_history(b.KEY)
            tree = ttk.Treeview(frame, columns=("time", "runs", "result", "problems"), show="tree headings")
            tree.heading("#0", text="Board")
            for col, w in (("time", 140), ("runs", 50), ("result", 110), ("problems", 460)):
                tree.heading(col, text=col.capitalize())
                tree.column(col, width=w)
            tree.column("#0", width=110)
            for status, color in COLORS.items():
                tree.tag_configure(status, foreground=color)
            for r in reversed(rows):
                tree.insert("", "end", text=r.get("board", "?"),
                            values=(r.get("time", ""), r.get("runs", ""), r.get("result", ""),
                                    r.get("problems", "")),
                            tags=(r.get("result", ""),))
            tree.pack(fill="both", expand=True)
            if not rows:
                ttk.Label(frame, text="No boards tested yet.").pack(pady=8)

    def _close(self):
        if self.ui:
            self.ui.stop()
        self.root.after(200, self.root.destroy)


def self_test() -> int:
    """Check a packaged build has everything it needs, without opening a window."""
    import importlib
    import sys

    import fc_board_test as fbt
    from . import VERSION

    problems = []
    for image in (fbt.TEST_IMAGE, fbt.RELEASE_IMAGE):
        if not image.exists():
            problems.append(f"missing {image.name}")
    backend = {"darwin": "bleak.backends.corebluetooth.scanner", "win32": "bleak.backends.winrt.scanner"}.get(
        sys.platform, "bleak.backends.bluezdbus.scanner")
    for module in ("serial.tools.list_ports", "pymavlink.mavutil", "pymavlink.dialects.v20.ardupilotmega",
                   "ardupilot_uploader", "firmware_updater", backend):
        try:
            importlib.import_module(module)
        except Exception as exc:
            problems.append(f"{module}: {exc}")
    print(f"{APP_TITLE} {VERSION} self-test: boards {', '.join(b.KEY for b in BOARDS)}")
    for problem in problems:
        print("  PROBLEM:", problem)
    print("OK" if not problems else "FAILED")
    return 1 if problems else 0


def main():
    import sys
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
