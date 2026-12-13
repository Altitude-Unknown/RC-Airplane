#!/usr/bin/env python3
"""
Quad tab for ASCEND Flight Control: everything a quad needs that a plane does
not. Motors (diagram and motor test), ESC calibration, motor spin setup and
the quad's settings, each on its own page.

The logic (motor layout, command values) is in quad_motors.py. Settings
changes go through the app's normal review-and-write path, so every write is
read back from the flight controller.
"""

from __future__ import annotations

import queue
import time
import tkinter as tk
from tkinter import messagebox, ttk

from param_catalog import COPTER_CATALOG
from params_view import ACCENT, BG, CHANGED, ERROR, LINE, MUTED, PANEL, TEXT, ScrollFrame, SettingsTab
from quad_motors import (
    CMD_MOTOR_TEST,
    ESC_CAL_AUTO,
    ESC_CAL_NORMAL,
    QUAD_X,
    TEST_PERCENT_MAX,
    TEST_SECONDS_MAX,
    is_quad_x,
    mavlink,
    motor_at,
    motor_stop_params,
    motor_test_params,
    spin_values,
    test_duration,
)

FONT = "TkDefaultFont"
OK_GREEN = "#1f8a4c"
NOT_QUAD = ("Connect a flight controller running the ASCEND quad firmware (ArduCopter). "
            "This tab works only with a quad. To turn a flight controller into a quad, see the Firmware page.")


def draw_motor_diagram(canvas: tk.Canvas, active: int | None = None, w: int = 380, h: int = 340):
    """Quad X seen from above, front at the top: motor letters, numbers and spin directions."""
    canvas.delete("all")
    cx, cy = w / 2, h / 2 + 8
    arm = 105
    canvas.create_polygon(cx - 12, 30, cx + 12, 30, cx, 12, fill=ACCENT, outline="")
    canvas.create_text(cx, 44, text="FRONT", fill=ACCENT, font=(FONT, 11, "bold"))
    for m in QUAD_X:
        mx, my = cx + m.x * arm * 0.72, cy + m.y * arm * 0.72
        canvas.create_line(cx, cy, mx, my, fill="#94a3b8", width=8, capstyle="round")
    canvas.create_rectangle(cx - 30, cy - 22, cx + 30, cy + 22, fill="#0a5f6b", outline="")
    canvas.create_text(cx, cy, text="FC", fill="#ffffff", font=(FONT, 11, "bold"))
    for m in QUAD_X:
        mx, my = cx + m.x * arm * 0.72, cy + m.y * arm * 0.72
        on = active == m.order
        r = 38
        canvas.create_oval(mx - r, my - r, mx + r, my + r, fill="#fde68a" if on else "#eef5f7",
                           outline=CHANGED if on else "#0f7f8f", width=4 if on else 2)
        arrow = "↻" if m.spin == "CW" else "↺"
        canvas.create_text(mx, my - 12, text=f"{m.letter}", fill=TEXT, font=(FONT, 18, "bold"))
        canvas.create_text(mx, my + 10, text=f"{arrow} {m.spin}", fill=TEXT, font=(FONT, 12))
        below = 1 if m.y > 0 else -1
        canvas.create_text(mx, my + below * (r + 12), text=f"Motor {m.number} · output {m.number}",
                           fill=MUTED, font=(FONT, 10))


class QuadTab(tk.Frame):
    def __init__(self, parent, app, settings_actions, units=None):
        super().__init__(parent, bg=BG)
        self.app = app
        self.store = app.param_store
        self.events: queue.Queue = queue.Queue()
        self.listening_link = None
        self.run: dict | None = None  # running motor test
        self.last_fc_note = ""

        header = tk.Frame(self, bg=BG)
        header.pack(fill="x", padx=16, pady=(14, 6))
        tk.Label(header, text="Quad", bg=BG, fg=TEXT, font=(FONT, 20, "bold")).pack(anchor="w")
        self.state_var = tk.StringVar(value=NOT_QUAD)
        tk.Label(header, textvariable=self.state_var, bg=BG, fg=MUTED, font=(FONT, 12), justify="left",
                 wraplength=900).pack(anchor="w")

        self.pages = ttk.Notebook(self)
        self.pages.pack(fill="both", expand=True, padx=16, pady=(4, 16))
        self.motors_page = ScrollFrame(self.pages)
        self.esc_page = ScrollFrame(self.pages)
        self.spin_page = ScrollFrame(self.pages)
        self.firmware_page = ScrollFrame(self.pages)
        self.settings = SettingsTab(self.pages, self.store, settings_actions, units,
                                    catalog=COPTER_CATALOG, title="Quad Settings")
        self.pages.add(self.motors_page, text="Motors")
        self.pages.add(self.esc_page, text="ESC Calibration")
        self.pages.add(self.spin_page, text="Motor Spin")
        self.pages.add(self.settings, text="Quad Settings")
        self.pages.add(self.firmware_page, text="Firmware")

        self.props_off_var = tk.BooleanVar(value=False)
        self.percent_var = tk.IntVar(value=7)
        self.seconds_var = tk.IntVar(value=2)
        self.spin_percent_var = tk.IntVar(value=10)
        self.motor_msg_var = tk.StringVar(value="")
        self.spin_msg_var = tk.StringVar(value="")
        self.frame_var = tk.StringVar(value="")
        self.esc_state_var = tk.StringVar(value="")
        self.spin_state_var = tk.StringVar(value="")

        self.build_motors(self.motors_page.body)
        self.build_esc(self.esc_page.body)
        self.build_spin(self.spin_page.body)
        self.build_firmware(self.firmware_page.body)
        self.store.subscribe(self.on_params)
        self.on_params()
        self.after(100, self.poll)

    # -- shared pieces -------------------------------------------------------------

    def card(self, body, title, intro):
        tk.Label(body, text=title, bg=BG, fg=TEXT, font=(FONT, 17, "bold")).pack(anchor="w", pady=(8, 2))
        tk.Label(body, text=intro, bg=BG, fg=MUTED, font=(FONT, 13), justify="left",
                 wraplength=760).pack(anchor="w", pady=(0, 10))
        card = tk.Frame(body, bg=PANEL, highlightbackground=LINE, highlightthickness=1, padx=18, pady=16)
        card.pack(fill="x")
        return card

    def steps(self, parent, lines):
        for n, line in enumerate(lines, start=1):
            row = tk.Frame(parent, bg=PANEL)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=f"{n}.", bg=PANEL, fg=ACCENT, font=(FONT, 13, "bold"), width=2,
                     anchor="ne").pack(side="left", anchor="n")
            tk.Label(row, text=line, bg=PANEL, fg=TEXT, font=(FONT, 13), justify="left",
                     wraplength=640).pack(side="left", anchor="w", padx=(4, 0))

    def props_check(self, parent):
        ttk.Checkbutton(parent, text="The propellers are OFF", variable=self.props_off_var,
                        style="Panel.TCheckbutton").pack(anchor="w", pady=(10, 0))

    def is_copter(self) -> bool:
        link = self.app.fc_link
        return bool(link and link.status.connected and link.status.is_copter)

    def ready(self, title: str, props: bool = True) -> bool:
        link = self.app.fc_link
        if link is None or not link.status.connected:
            messagebox.showwarning(title, "Connect to the flight controller first.")
            return False
        if not link.status.is_copter:
            messagebox.showwarning(title, NOT_QUAD)
            return False
        if link.status.armed:
            messagebox.showwarning(title, "The quad is armed. Disarm it first.")
            return False
        if self.app.fc_busy:
            messagebox.showinfo(title, "A flight controller transfer is running. Try again when it finishes.")
            return False
        if props and not self.props_off_var.get():
            messagebox.showwarning(title, "Take the propellers off, then tick “The propellers are OFF”.")
            return False
        return True

    def param(self, name: str) -> float | None:
        return self.store.value(name) if name in self.store.params else None

    # -- motors ----------------------------------------------------------------------

    def build_motors(self, body):
        card = self.card(body, "Motor order and direction",
                         "Spin each motor on its own, with the propellers off, and check it against the picture: "
                         "the right motor must spin, in the direction shown. ArduCopter numbers the motors of a "
                         "quad X as shown; the motor test runs them in the order A, B, C, D (clockwise from the "
                         "front right).")
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x")
        self.diagram = tk.Canvas(row, width=380, height=340, bg="#f8fafc", highlightthickness=1,
                                 highlightbackground=LINE)
        self.diagram.pack(side="left", anchor="n")
        draw_motor_diagram(self.diagram)
        side = tk.Frame(row, bg=PANEL)
        side.pack(side="left", fill="both", expand=True, padx=(18, 0))
        tk.Label(side, textvariable=self.frame_var, bg=PANEL, fg=MUTED, font=(FONT, 12), justify="left",
                 wraplength=330).pack(anchor="w")
        self.props_check(side)
        settings = tk.Frame(side, bg=PANEL)
        settings.pack(anchor="w", pady=(10, 0))
        tk.Label(settings, text="Throttle", bg=PANEL, fg=TEXT, font=(FONT, 13)).grid(row=0, column=0, sticky="w")
        ttk.Spinbox(settings, from_=1, to=TEST_PERCENT_MAX, textvariable=self.percent_var, width=5).grid(
            row=0, column=1, padx=6)
        tk.Label(settings, text="%", bg=PANEL, fg=MUTED).grid(row=0, column=2, sticky="w")
        tk.Label(settings, text="Time per motor", bg=PANEL, fg=TEXT, font=(FONT, 13)).grid(
            row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Spinbox(settings, from_=1, to=TEST_SECONDS_MAX, textvariable=self.seconds_var, width=5).grid(
            row=1, column=1, padx=6, pady=(6, 0))
        tk.Label(settings, text="s", bg=PANEL, fg=MUTED).grid(row=1, column=2, sticky="w", pady=(6, 0))
        buttons = tk.Frame(side, bg=PANEL)
        buttons.pack(anchor="w", pady=(12, 0))
        for i, m in enumerate(QUAD_X):
            ttk.Button(buttons, text=f"Spin {m.letter} ({m.place})", width=20,
                       command=lambda o=m.order: self.start_test(o, 1, self.percent_var, self.motor_msg_var)).grid(
                row=i // 2, column=i % 2, padx=(0, 6), pady=3, sticky="w")
        row2 = tk.Frame(side, bg=PANEL)
        row2.pack(anchor="w", pady=(6, 0))
        ttk.Button(row2, text="Spin All, A to D", style="Accent.TButton",
                   command=lambda: self.start_test(1, 4, self.percent_var, self.motor_msg_var)).pack(side="left")
        ttk.Button(row2, text="Stop", command=self.stop_test).pack(side="left", padx=(8, 0))
        tk.Label(side, textvariable=self.motor_msg_var, bg=PANEL, fg=TEXT, font=(FONT, 13, "bold"),
                 justify="left", wraplength=330).pack(anchor="w", pady=(12, 0))

        fix = self.card(body, "If something is wrong",
                        "Fix it before the propellers go on. A quad with a motor in the wrong place or spinning the "
                        "wrong way flips over the moment it leaves the ground.")
        self.steps(fix, [
            "The wrong motor spins: move the ESC signal leads so that motor n is plugged into flight controller "
            "output n (outputs 1-4 on J3 pins 3, 6, 9 and 12).",
            "A motor spins the wrong way: swap any two of the three wires between that motor and its ESC.",
            "Nothing spins: read the message under the buttons. Motors need the battery connected (USB does not "
            "power the ESCs), and calibrated ESCs (ESC Calibration page).",
            "Propellers: CW motors take CW (\"R\" / reversed) propellers and CCW motors normal ones, with the "
            "curved leading edge going first.",
        ])

    # -- ESC calibration ------------------------------------------------------------------

    def build_esc(self, body):
        card = self.card(body, "ESC calibration",
                         "Teaches all four ESCs the same throttle range (MOT_PWM_MIN to MOT_PWM_MAX), so the motors "
                         "start and speed up together. Do it once for new ESCs, and again whenever an ESC is "
                         "replaced. The flight controller does it at its next power-up.")
        tk.Label(card, textvariable=self.esc_state_var, bg=PANEL, fg=TEXT, font=(FONT, 13, "bold"),
                 justify="left", wraplength=700).pack(anchor="w", pady=(0, 10))
        self.steps(card, [
            "Take the propellers off.",
            "Click Set Up ESC Calibration and confirm. The flight controller saves “calibrate ESCs at the next "
            "power-up”.",
            "Unplug the battery and the USB cable.",
            "Plug in the battery only. The flight controller sends full throttle for 5 seconds, then zero. The "
            "ESCs beep as they learn the top and the bottom of the range. Keep clear of the motors.",
            "When the beeping stops (about 10 seconds), unplug the battery. The flight controller has already "
            "gone back to normal start-ups.",
            "Reconnect and spin all motors on the Motors page: they should all start at the same throttle.",
        ])
        self.props_check(card)
        row = tk.Frame(card, bg=PANEL)
        row.pack(fill="x", pady=(14, 0))
        ttk.Button(row, text="Set Up ESC Calibration…", style="Accent.TButton",
                   command=self.esc_start).pack(side="left")
        ttk.Button(row, text="Cancel It", command=self.esc_cancel).pack(side="left", padx=(8, 0))
        tk.Label(card, text="This works with ESCs that take their throttle range from full throttle at power-up, "
                            "as most airplane ESCs do. ESCs that only accept a programming card or DShot don't "
                            "need it.",
                 bg=PANEL, fg=MUTED, font=(FONT, 12), justify="left", wraplength=700).pack(anchor="w", pady=(10, 0))

    def esc_start(self):
        if not self.ready("ESC Calibration"):
            return
        if "ESC_CALIBRATION" not in self.store.params:
            messagebox.showwarning("ESC Calibration", "Load the settings first (Quad Settings page).")
            return
        if not messagebox.askyesno(
                "ESC Calibration",
                "At the next power-up the flight controller will send FULL THROTTLE to all four motors for "
                "5 seconds.\n\nAre the propellers off? Write the change now?", icon="warning"):
            return
        self.store.stage("ESC_CALIBRATION", ESC_CAL_AUTO)
        self.app.write_params()

    def esc_cancel(self):
        if not self.ready("ESC Calibration", props=False):
            return
        if self.param("ESC_CALIBRATION") in (None, ESC_CAL_NORMAL):
            messagebox.showinfo("ESC Calibration", "No ESC calibration is set up.")
            return
        self.store.stage("ESC_CALIBRATION", ESC_CAL_NORMAL)
        self.app.write_params()

    # -- motor spin -------------------------------------------------------------------------

    # -- firmware --------------------------------------------------------------------

    def build_firmware(self, body):
        card = self.card(body, "Quad firmware",
                         "The ASCEND flight controller flies a quad with ArduCopter firmware. The latest tested "
                         "version is published with every ASCEND software release, next to the airplane "
                         "firmware, and the RC Configurator tab installs it.")
        self.steps(card, [
            "Take the propellers off and disconnect the flight battery. Connect the flight controller's USB.",
            "Changing an airplane flight controller to a quad ERASES all its parameters and calibrations. "
            "Connect first and save a backup (All Parameters → Save Backup…). Updating a quad keeps them.",
            "Click Open Firmware Update. In the RC Configurator tab, click Check GitHub, select the flight "
            "controller's USB port, and click Download and Flash Latest.",
            "Reconnect here. After a change from airplane, redo the accelerometer and compass calibration "
            "(Calibration tab) and set up the ESCs and motors on the pages of this tab.",
        ])
        ttk.Button(card, text="Open Firmware Update", style="Accent.TButton",
                   command=self.open_firmware_update).pack(anchor="w", pady=(14, 0))

    def open_firmware_update(self):
        configurator = getattr(self.app, "configurator", None)
        if configurator is None:
            messagebox.showerror("Quad firmware", "The RC Configurator could not be loaded in this app.")
            return
        self.app.notebook.select(configurator)
        configurator.show_firmware_update("flight_controller_quad")

    def build_spin(self, body):
        card = self.card(body, "Motor spin when armed",
                         "When the quad is armed with the throttle down, the motors idle at MOT_SPIN_ARM so you can "
                         "see it is armed. MOT_SPIN_MIN is the lowest throttle used in flight; it must be high "
                         "enough that no motor ever stalls. Find the lowest throttle at which every motor starts "
                         "and runs smoothly.")
        tk.Label(card, textvariable=self.spin_state_var, bg=PANEL, fg=TEXT, font=(FONT, 13, "bold"),
                 justify="left", wraplength=700).pack(anchor="w", pady=(0, 10))
        self.steps(card, [
            "Take the propellers off and connect the battery.",
            "Start at 5% and click Spin All. Watch every motor.",
            "If any motor does not start, or stutters, raise the throttle 1% and spin again.",
            "At the lowest throttle where all four start and spin smoothly every time, click Use This Throttle. "
            "MOT_SPIN_ARM becomes that value and MOT_SPIN_MIN 3% more.",
        ])
        self.props_check(card)
        row = tk.Frame(card, bg=PANEL)
        row.pack(anchor="w", pady=(12, 0))
        ttk.Button(row, text="−1%", width=4, command=lambda: self.nudge_spin(-1)).pack(side="left")
        ttk.Spinbox(row, from_=1, to=20, textvariable=self.spin_percent_var, width=5).pack(side="left", padx=6)
        ttk.Button(row, text="+1%", width=4, command=lambda: self.nudge_spin(1)).pack(side="left")
        ttk.Button(row, text="Spin All", style="Accent.TButton",
                   command=lambda: self.start_test(1, 4, self.spin_percent_var, self.spin_msg_var)).pack(
            side="left", padx=(14, 0))
        ttk.Button(row, text="Stop", command=self.stop_test).pack(side="left", padx=(8, 0))
        ttk.Button(row, text="Use This Throttle", command=self.use_spin).pack(side="left", padx=(14, 0))
        tk.Label(card, textvariable=self.spin_msg_var, bg=PANEL, fg=TEXT, font=(FONT, 13, "bold"),
                 justify="left", wraplength=700).pack(anchor="w", pady=(12, 0))

    def nudge_spin(self, step: int):
        try:
            value = int(self.spin_percent_var.get())
        except (tk.TclError, ValueError):
            value = 10
        self.spin_percent_var.set(max(1, min(20, value + step)))

    def use_spin(self):
        if not self.ready("Motor Spin", props=False):
            return
        if "MOT_SPIN_ARM" not in self.store.params or "MOT_SPIN_MIN" not in self.store.params:
            messagebox.showwarning("Motor Spin", "Load the settings first (Quad Settings page).")
            return
        try:
            percent = int(self.spin_percent_var.get())
        except (tk.TclError, ValueError):
            messagebox.showwarning("Motor Spin", "Enter a whole-number throttle percentage.")
            return
        arm, spin_min = spin_values(percent)
        self.store.stage("MOT_SPIN_ARM", arm)
        self.store.stage("MOT_SPIN_MIN", spin_min)
        self.app.write_params()

    # -- motor test -----------------------------------------------------------------------------

    def start_test(self, order: int, count: int, percent_var: tk.IntVar, msg_var: tk.StringVar):
        if not self.ready("Motor Test"):
            return
        if self.run is not None:
            messagebox.showinfo("Motor Test", "A motor test is already running. Wait for it or click Stop.")
            return
        try:
            percent = int(percent_var.get())
            seconds = int(self.seconds_var.get())
        except (tk.TclError, ValueError):
            messagebox.showwarning("Motor Test", "Enter whole numbers for the throttle and the time.")
            return
        params = motor_test_params(order, percent, seconds, count)
        seconds = params[3]
        self.run = dict(first=order, count=count, seconds=seconds, started=time.monotonic(),
                        end=time.monotonic() + test_duration(seconds, count) + 0.3, msg_var=msg_var,
                        acked=False, percent=params[2])
        self.last_fc_note = ""
        names = ", ".join(m.letter for m in QUAD_X[order - 1:order - 1 + count])
        msg_var.set(f"Spinning {names} at {params[2]:g}%…")
        self.app.fc_link.command(CMD_MOTOR_TEST, *params)

    def stop_test(self):
        link = self.app.fc_link
        if link is not None and link.status.connected:
            link.command(CMD_MOTOR_TEST, *motor_stop_params())
        if self.run is not None:
            self.run["msg_var"].set("Stopped.")
        self.run = None
        draw_motor_diagram(self.diagram)

    # -- messages from the flight controller ---------------------------------------------------------

    def poll(self):
        link = self.app.fc_link
        if link is not self.listening_link:
            if self.listening_link is not None:
                self.listening_link.remove_listener(self.on_message)
            if link is not None:
                link.add_listener(self.on_message)
            self.listening_link = link
            self.update_state()
        try:
            while True:
                self.dispatch(self.events.get_nowait())
        except queue.Empty:
            pass
        run = self.run
        if run is not None:
            now = time.monotonic()
            if link is None or not link.status.connected:
                run["msg_var"].set("The connection to the flight controller was lost.")
                self.run = None
                draw_motor_diagram(self.diagram)
            elif now >= run["end"]:
                self.run = None
                draw_motor_diagram(self.diagram)
                if run["acked"]:
                    run["msg_var"].set(f"Done at {run['percent']:g}%. Did every motor start and spin the right way?")
            else:
                draw_motor_diagram(self.diagram, motor_at(now - run["started"], run["seconds"],
                                                          run["first"], run["count"]))
        self.after(100, self.poll)

    def on_message(self, msg):
        kind = msg.get_type()
        if kind in ("COMMAND_ACK", "STATUSTEXT", "HEARTBEAT"):
            self.events.put(msg)

    def dispatch(self, msg):
        kind = msg.get_type()
        if kind == "HEARTBEAT":
            self.update_state()
        elif kind == "STATUSTEXT":
            text = msg.text
            if text.startswith(("Motor Test", "ESC calibration")):
                self.last_fc_note = text
        elif kind == "COMMAND_ACK" and msg.command == CMD_MOTOR_TEST and self.run is not None:
            if msg.result == mavlink.MAV_RESULT_ACCEPTED:
                self.run["acked"] = True
            elif msg.result != mavlink.MAV_RESULT_IN_PROGRESS:
                run = self.run
                self.run = None
                draw_motor_diagram(self.diagram)
                reason = self.last_fc_note or "the flight controller refused the motor test"
                # The STATUSTEXT usually arrives just before the ACK; show it if it does.
                self.after(300, lambda: run["msg_var"].set(f"Not started: {self.last_fc_note or reason}."))

    # -- state ------------------------------------------------------------------------------------------

    def update_state(self):
        link = self.app.fc_link
        if link is None or not link.status.connected:
            self.state_var.set(NOT_QUAD)
        elif not link.status.is_copter:
            self.state_var.set("The connected flight controller runs airplane firmware. " + NOT_QUAD)
        else:
            self.state_var.set("Quad connected. Work through the pages from left to right on a new quad: Motors, "
                               "ESC Calibration, Motor Spin, then Quad Settings. Accelerometer, level, compass and "
                               "radio are on the Calibration tab.")

    def on_params(self):
        fc, ft = self.param("FRAME_CLASS"), self.param("FRAME_TYPE")
        if fc is None:
            self.frame_var.set("Frame: load the settings to check it.")
        elif is_quad_x(fc, ft):
            self.frame_var.set("Frame: quad X (FRAME_CLASS 1, FRAME_TYPE 1), as pictured.")
        else:
            self.frame_var.set(f"Frame: FRAME_CLASS {fc:g}, FRAME_TYPE {ft:g}. The picture shows a quad X "
                               "(1 and 1); motor places differ on other frames.")
        esc = self.param("ESC_CALIBRATION")
        lo, hi = self.param("MOT_PWM_MIN"), self.param("MOT_PWM_MAX")
        rng = f" Range {lo:g}-{hi:g} µs (MOT_PWM_MIN-MAX)." if lo is not None and hi is not None else ""
        if esc is None:
            self.esc_state_var.set("Load the settings to see the ESC calibration state.")
        elif int(esc) == ESC_CAL_AUTO:
            self.esc_state_var.set("Set up: the ESCs calibrate at the next battery power-up (steps 3-5)." + rng)
        else:
            self.esc_state_var.set("Normal start-up (no calibration pending)." + rng)
        arm, spin_min = self.param("MOT_SPIN_ARM"), self.param("MOT_SPIN_MIN")
        if arm is None or spin_min is None:
            self.spin_state_var.set("Load the settings to see the current values.")
        else:
            self.spin_state_var.set(f"Now: armed idle (MOT_SPIN_ARM) {arm * 100:.1f}%, lowest in flight "
                                    f"(MOT_SPIN_MIN) {spin_min * 100:.1f}%.")
