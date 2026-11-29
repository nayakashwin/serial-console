#!/usr/bin/env python3
"""
Arduino Serial Console — a small desktop app for talking to an Arduino over USB.

Works as a monitor (everything the board prints shows up live, optionally saved
to a file) and as a request/response tool (type a command, send it, watch the
reply land in the same log).

Usage:
    arduino-serial-gui [--port /dev/ttyACM0] [--baud 115200]
"""

import argparse
import datetime
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

import serial
from serial.tools import list_ports

APP_TITLE = "Arduino Serial Console"
DEFAULT_BAUD = 115200
BAUD_CHOICES = (9600, 19200, 38400, 57600, 115200, 230400, 250000, 500000, 1000000)

MAX_LOG_LINES = 5000
READ_POLL_SECONDS = 0.1

ESP32_BRIDGES = {("10c4", "ea60")}

ESCAPES = {
    "\\": "\\",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "0": "\0",
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "v": "\v",
}


# --------------------------------------------------------------------------
# Port discovery
# --------------------------------------------------------------------------

def port_id(port):
    vid = "{:04x}".format(port.vid) if port.vid is not None else "????"
    pid = "{:04x}".format(port.pid) if port.pid is not None else "????"
    return vid, pid


def port_description(port):
    description = (port.description or "").strip()
    head, _, tail = description.partition(" - ")
    if head and head == tail:
        return head
    return description or "serial port"


def port_label(port):
    vid, pid = port_id(port)
    tag = "  [ESP32]" if (vid, pid) in ESP32_BRIDGES else ""
    return "{}  —  {}  ({}:{}){}".format(port.device, port_description(port), vid, pid, tag)


def port_device(label):
    return label.split("  —")[0].strip()


def is_usb_serial(port):
    return os.path.basename(port.device).startswith(("ttyUSB", "ttyACM"))


def detect_ports():
    return sorted(
        (p for p in list_ports.comports() if is_usb_serial(p)),
        key=lambda p: p.device,
    )


def guess_device(ports):
    """Prefer an Arduino-ish port, and never preselect the ESP32 bridge."""
    if not ports:
        return None
    arduino = [p for p in ports if port_id(p) not in ESP32_BRIDGES]
    if arduino:
        return arduino[0].device
    return ports[0].device


def unescape(text):
    out = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            nxt = text[index + 1]
            if nxt == "x" and index + 3 < len(text):
                try:
                    out.append(chr(int(text[index + 2:index + 4], 16)))
                    index += 4
                    continue
                except ValueError:
                    pass
            if nxt in ESCAPES:
                out.append(ESCAPES[nxt])
                index += 2
                continue
        out.append(char)
        index += 1
    return "".join(out)


def printable(chunk):
    parts = []
    for byte in chunk:
        if byte in (0x0A, 0x0D) or 0x20 <= byte < 0x7F:
            parts.append(chr(byte))
        else:
            parts.append("<{:02x}>".format(byte))
    return "".join(parts)


# --------------------------------------------------------------------------
# Serial worker
# --------------------------------------------------------------------------

class SerialWorker(threading.Thread):
    """Owns the serial port; pushes received bytes into a queue for the GUI."""

    def __init__(self, device, baud, rx_queue, stop_event):
        super().__init__(daemon=True)
        self.device = device
        self.baud = baud
        self.rx_queue = rx_queue
        self.stop_event = stop_event
        self.error = None
        self.bytes_rx = 0
        self.bytes_tx = 0
        self._conn = None

    def run(self):
        try:
            conn = serial.Serial(
                self.device,
                self.baud,
                timeout=READ_POLL_SECONDS,
                write_timeout=1.0,
            )
        except Exception as exc:
            self.error = str(exc)
            self.rx_queue.put(("error", str(exc)))
            return

        self._conn = conn
        self.rx_queue.put(("open", self.device))
        buffer = bytearray()
        try:
            while not self.stop_event.is_set():
                waiting = conn.in_waiting
                chunk = conn.read(waiting if waiting else 1)
                if not chunk:
                    continue
                self.bytes_rx += len(chunk)
                buffer.extend(chunk)
                while True:
                    newline = buffer.find(b"\n")
                    if newline < 0:
                        break
                    line = bytes(buffer[:newline])
                    del buffer[:newline + 1]
                    self.rx_queue.put(("line", line.rstrip(b"\r")))
                if len(buffer) >= 4096:
                    self.rx_queue.put(("line", bytes(buffer)))
                    buffer.clear()
        except Exception as exc:
            if not self.stop_event.is_set():
                self.error = str(exc)
                self.rx_queue.put(("error", str(exc)))
        finally:
            self._conn = None
            try:
                conn.close()
            except Exception:
                pass
            self.rx_queue.put(("closed", self.bytes_rx))

    def write(self, payload):
        if self._conn is None or not self._conn.is_open:
            return 0
        written = self._conn.write(payload)
        self.bytes_tx += written
        return written


# --------------------------------------------------------------------------
# GUI
# --------------------------------------------------------------------------

class Console(tk.Tk):
    POLL_MS = 60

    def __init__(self, start_port=None, start_baud=DEFAULT_BAUD):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("920x660")
        self.minsize(720, 540)

        self.worker = None
        self.stop_event = None
        self.rx_queue = queue.Queue()
        self.ports = []

        self.port_var = tk.StringVar()
        self.baud_var = tk.IntVar(value=start_baud)
        self.status_var = tk.StringVar(value="Disconnected")
        self.append_newline = tk.BooleanVar(value=True)
        self.autoscroll = tk.BooleanVar(value=True)
        self.show_timestamp = tk.BooleanVar(value=True)
        self.rx_var = tk.StringVar(value="0 B")
        self.tx_var = tk.StringVar(value="0 B")

        self._build_widgets()
        self._refresh_ports()
        if start_port and start_port not in self.port_combo["values"]:
            self.port_combo["values"] = (start_port,) + tuple(self.port_combo["values"])
        self.port_var.set(start_port or guess_device(self.ports) or "")
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(self.POLL_MS, self._drain)

    # -- layout ----------------------------------------------------------

    def _build_widgets(self):
        outer = ttk.Frame(self, padding=8)
        outer.pack(fill="both", expand=True)

        conn = ttk.LabelFrame(outer, text="Connection", padding=6)
        conn.pack(fill="x")
        conn.columnconfigure(4, weight=1)

        ttk.Label(conn, text="Port").grid(row=0, column=0, sticky="w")
        self.port_combo = ttk.Combobox(conn, textvariable=self.port_var, width=44, state="readonly")
        self.port_combo.grid(row=0, column=1, sticky="ew", padx=(4, 10))

        ttk.Button(conn, text="Refresh", command=self._refresh_ports).grid(row=0, column=2)

        ttk.Label(conn, text="Baud").grid(row=0, column=3, sticky="w", padx=(10, 0))
        self.baud_combo = ttk.Combobox(
            conn, textvariable=self.baud_var, width=10, state="readonly",
            values=[str(b) for b in BAUD_CHOICES],
        )
        self.baud_combo.grid(row=0, column=4, sticky="w", padx=(4, 0))

        self.connect_btn = ttk.Button(conn, text="Connect", command=self._toggle_connection)
        self.connect_btn.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        log_frame = ttk.LabelFrame(outer, text="Received", padding=6)
        log_frame.pack(fill="both", expand=True, pady=8)
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

        self.log = ScrolledText(
            log_frame, wrap="none", height=18, font=("DejaVu Sans Mono", 10), state="disabled"
        )
        self.log.grid(row=0, column=0, sticky="nsew")
        self.log.tag_configure("meta", foreground="#666666")
        self.log.tag_configure("tx", foreground="#0b5394")
        self.log.tag_configure("rx", foreground="#1a7f37")
        self.log.tag_configure("error", foreground="#b02a37")

        tools = ttk.Frame(log_frame)
        tools.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(tools, text="Timestamp", variable=self.show_timestamp).pack(side="left")
        ttk.Checkbutton(tools, text="Auto-scroll", variable=self.autoscroll).pack(side="left", padx=12)
        ttk.Checkbutton(tools, text="Append newline (\\n)", variable=self.append_newline).pack(side="left")
        ttk.Button(tools, text="Save log…", command=self._save_log).pack(side="right")
        ttk.Button(tools, text="Clear", command=self._clear_log).pack(side="right", padx=6)

        send = ttk.LabelFrame(outer, text="Send", padding=6)
        send.pack(fill="x")
        send.columnconfigure(0, weight=1)

        self.send_var = tk.StringVar()
        self.send_entry = ttk.Entry(send, textvariable=self.send_var, font=("DejaVu Sans Mono", 10))
        self.send_entry.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        self.send_entry.bind("<Return>", lambda _event: self._send())
        self.send_btn = ttk.Button(send, text="Send", command=self._send)
        self.send_btn.grid(row=0, column=1)

        status = ttk.Frame(outer)
        status.pack(fill="x", pady=(8, 0))
        ttk.Label(status, textvariable=self.status_var).pack(side="left")
        ttk.Label(status, text="RX ").pack(side="left", padx=(20, 0))
        ttk.Label(status, textvariable=self.rx_var).pack(side="left")
        ttk.Label(status, text="TX ").pack(side="left", padx=(12, 0))
        ttk.Label(status, textvariable=self.tx_var).pack(side="left")
        ttk.Label(status, text="Escapes: \\n \\r \\t \\xNN").pack(side="right")

    # -- port list -------------------------------------------------------

    def _refresh_ports(self):
        previous = self.port_var.get()
        self.ports = detect_ports()
        labels = [port_label(p) for p in self.ports]
        self.port_combo["values"] = labels
        for label in labels:
            if port_device(label) == previous:
                self.port_var.set(label)
                break
        else:
            device = guess_device(self.ports)
            for label in labels:
                if port_device(label) == device:
                    self.port_var.set(label)
                    break

    def _selected_device(self):
        device = port_device(self.port_var.get())
        return device if device.startswith("/dev/") else None

    # -- connection ------------------------------------------------------

    def _toggle_connection(self):
        if self.worker and self.worker.is_alive():
            self._disconnect()
        else:
            self._connect()

    def _connect(self):
        device = self._selected_device()
        if not device:
            messagebox.showwarning(APP_TITLE, "No serial port selected.\n\nPlug the Arduino in and press Refresh.")
            return
        self.stop_event = threading.Event()
        self.worker = SerialWorker(device, self.baud_var.get(), self.rx_queue, self.stop_event)
        self.worker.start()
        self._set_connected_ui(True)

    def _disconnect(self):
        if self.stop_event:
            self.stop_event.set()
        self._set_connected_ui(False)
        self.status_var.set("Disconnected")

    def _set_connected_ui(self, connected):
        state = "disabled" if connected else "normal"
        send_state = "normal" if connected else "disabled"
        self.connect_btn.configure(text="Disconnect" if connected else "Connect")
        self.port_combo.configure(state=state)
        self.baud_combo.configure(state=state)
        self.send_btn.configure(state=send_state)
        self.send_entry.configure(state=send_state)
        if connected:
            self.status_var.set("Connecting to {}…".format(self._selected_device()))

    # -- log -------------------------------------------------------------

    def _append(self, text, tag=None):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n", tag or ())
        if int(self.log.index("end-1c").split(".")[0]) > MAX_LOG_LINES:
            self.log.delete("1.0", "1000.0")
        self.log.configure(state="disabled")
        if self.autoscroll.get():
            self.log.see("end")

    def _stamp(self):
        if not self.show_timestamp.get():
            return ""
        return datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3] + " "

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _save_log(self):
        path = filedialog.asksaveasfilename(
            title="Save received log",
            defaultextension=".log",
            filetypes=[("Log files", "*.log"), ("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", errors="replace") as handle:
                handle.write(self.log.get("1.0", "end-1c"))
                handle.write("\n")
        except OSError as exc:
            messagebox.showerror(APP_TITLE, "Could not save log:\n{}".format(exc))
            return
        self.status_var.set("Log saved to {}".format(path))

    # -- sending ---------------------------------------------------------

    def _send(self):
        if not self.worker or not self.worker.is_alive():
            messagebox.showinfo(APP_TITLE, "Not connected — press Connect first.")
            return
        payload = unescape(self.send_var.get())
        if self.append_newline.get():
            payload += "\n"
        if not payload:
            return
        try:
            self.worker.write(payload.encode("latin-1", errors="replace"))
        except Exception as exc:
            self._append("send failed: {}".format(exc), "error")
            return
        self._append("TX {}".format(printable(payload.encode("latin-1", errors="replace"))), "tx")
        self.send_var.set("")
        self.send_entry.focus_set()
        self.tx_var.set(human_bytes(self.worker.bytes_tx))

    # -- reader pump -----------------------------------------------------

    def _drain(self):
        while True:
            try:
                kind, payload = self.rx_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "open":
                self.status_var.set("Connected to {} @ {}".format(payload, self.baud_var.get()))
            elif kind == "line":
                self._append(self._stamp() + printable(payload), "rx")
            elif kind == "error":
                self._append("error: {}".format(payload), "error")
                self.status_var.set("Connection lost")
                self._set_connected_ui(False)
            elif kind == "closed":
                self.rx_var.set(human_bytes(payload))
                if self.worker:
                    self.tx_var.set(human_bytes(self.worker.bytes_tx))
                if self.status_var.get().startswith("Connected"):
                    self.status_var.set("Disconnected")
                self._set_connected_ui(False)
        if self.worker and self.worker.is_alive():
            self.rx_var.set(human_bytes(self.worker.bytes_rx))
            self.tx_var.set(human_bytes(self.worker.bytes_tx))
        self.after(self.POLL_MS, self._drain)

    def _on_close(self):
        self._disconnect()
        self.destroy()


def human_bytes(count):
    if count < 1024:
        return "{} B".format(count)
    if count < 1024 * 1024:
        return "{:.1f} kB".format(count / 1024)
    return "{:.1f} MB".format(count / 1024 / 1024)


def main():
    parser = argparse.ArgumentParser(description=APP_TITLE)
    parser.add_argument("--port", help="serial device, e.g. /dev/ttyACM0")
    parser.add_argument("--baud", type=int, default=DEFAULT_BAUD, choices=BAUD_CHOICES)
    args = parser.parse_args()

    app = Console(start_port=args.port, start_baud=args.baud)
    app.mainloop()


if __name__ == "__main__":
    main()
