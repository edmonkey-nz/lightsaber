#!/usr/bin/env python3
"""lightsaber launcher: a small desktop window that starts the app and stops it again.

Without it, a show means a terminal, `.venv/bin/python run.py --web --open default`, and
Ctrl+C. This window does that for you, and stays up as the one place to see whether the
server is alive:

* finds lightsaber already running on 8080-8089 and attaches to it, or starts the server on
  8080 (the next free port if another app, e.g. promptwaver, has it),
* shows the start-up as it happens: the server's own log, and a status line once it answers,
* opens the editor in lightsaber's own Chrome profile via lightsaber/browser.py, the same path
  as `run.py --open`, so the GPU handling and "already open" check are shared, not copied,
* Restart server (after a Python change: the editor and outputs reconnect by themselves),
* Stop closes the lightsaber Chrome (editor and outputs) and stops the server.

Ported from chromagraph's scripts/launcher.py (itself modelled on promptwaver's gui.py):
stdlib tkinter only. Tk owns the main thread and no other thread touches a widget: workers
post to a queue that Tk's `after()` timer drains.

The server is started in a session of its own with its log going to a FILE, never a pipe to
this window, so closing the launcher can't take the show down with it. Closing the window
asks whether to stop lightsaber or leave it running; a later launcher attaches to it again
(its pid file says this launcher family started it, so that one can stop it too).

Run it:          .venv/bin/python launcher.py [--port 8080] [--gpu default|nvidia] [--no-editor]
Menu entry:      .venv/bin/python launcher.py --install    (~/.local/share/applications)
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV_PY = ROOT / ".venv" / "bin" / "python"
ICON = ROOT / "lightsaber" / "web" / "static" / "lightsaber.png"
LOG_DIR = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "lightsaber"
PORTS = range(8080, 8090)
POLL_MS = 250
STATUS_EVERY_S = 1.0
START_TIMEOUT_S = 60
STOP_TIMEOUT_S = 8
LOG_LINES = 400


# ---- small helpers (no Tk) ---------------------------------------------------------------


def probe(port: int, timeout: float = 1.0) -> dict | None:
    """/api/status if a LIGHTSABER answers on this port, else None. Answering isn't enough:
    promptwaver and chromagraph also sit on 8080 and also speak HTTP."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=timeout) as r:
            st = json.loads(r.read() or b"null")
    except Exception:
        return None
    return st if isinstance(st, dict) and st.get("app") == "lightsaber" else None


def port_free(port: int) -> bool:
    """Same test as run.py's _port_free: SO_REUSEADDR, so TIME_WAIT after a restart is free."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def cmdline(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return f.read().decode(errors="replace").split("\0")
    except OSError:
        return []


def alive(pid: int) -> bool:
    """Running, not just not yet reaped (a zombie still answers kill(pid, 0))."""
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[0] != b"Z"
    except (OSError, IndexError):
        return True


def is_our_server(pid: int) -> bool:
    """A pid file can outlive its process (a reboot), and the pid be reused by anything."""
    args = cmdline(pid)
    return alive(pid) and any(a.endswith("run.py") for a in args) and "--web" in args


def chrome_pids(profile: str) -> list[int]:
    """Main processes of the lightsaber Chrome. Its helpers (`--type=gpu-process` and so on)
    carry the same profile flag but must not be signalled. Same rule as chromagraph's."""
    flag = f"--user-data-dir={profile}"
    pids = []
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        args = " ".join(cmdline(int(entry))).split(" ")
        if flag in args and not any(a.startswith("--type=") for a in args):
            pids.append(int(entry))
    return pids


def stop_pids(pids: list[int], wait_s: float) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    until = time.monotonic() + wait_s
    while any(alive(p) for p in pids) and time.monotonic() < until:
        time.sleep(0.1)
    for pid in pids:
        if alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def summary(st: dict) -> str:
    """The status line: project, show state, and each window's fps and GPU."""
    show = "paused" if st.get("frozen") else "running" if st.get("active") else "stopped"
    parts = [f"project “{st.get('project') or '?'}”", f"show {show}"]
    wins = [w for w in st.get("windows", []) if isinstance(w, dict)]
    outs = [w for w in wins if str(w.get("role", "")).startswith("output")]
    for w in outs:
        parts.append(f"{w.get('role')}: {w.get('fps', 0)} fps on {w.get('gpu') or '?'}")
    if not outs:
        parts.append("no output open")
    return "   ·   ".join(parts)


# ---- the launcher ------------------------------------------------------------------------


class Launcher:
    """Everything that isn't Tk: the server process and the jobs. Jobs run on worker threads
    and report through `post(kind, payload)`, which only puts on a queue."""

    def __init__(self, port: int, gpu: str, post):
        self.want_port = port
        self.port = port
        self.gpu = gpu
        self.post = post
        self.server: subprocess.Popen | None = None
        self.server_pid: int | None = None   # ours, possibly started by an earlier launcher
        self.attached_foreign = False        # someone else's (a terminal): Stop leaves it
        self.ready = threading.Event()
        self.stopping = threading.Event()
        self.lock = threading.Lock()         # one start/stop/restart at a time

    @property
    def base(self) -> str:
        return f"http://localhost:{self.port}"

    @property
    def log_file(self) -> Path:
        return LOG_DIR / f"server-{self.port}.log"

    @property
    def pid_file(self) -> Path:
        return LOG_DIR / f"server-{self.port}.pid"

    def info(self, text: str) -> None:
        self.post("log", f"[launcher] {text}")

    def owns_server(self) -> bool:
        return self.server_pid is not None and not self.attached_foreign

    # -- start-up --

    def start(self, open_editor: bool) -> None:
        with self.lock:
            try:
                self._start()
            except Exception as err:  # shown, never raised: the window stays to explain
                self.post("error", str(err))
                return
            self.stopping.clear()
            self.ready.set()
            self.post("ready", None)
        if open_editor:
            self.open_editor()

    def _start(self) -> None:
        self.post("status", "looking for a running lightsaber…")
        self.post("busy", True)
        for p in [self.want_port, *[p for p in PORTS if p != self.want_port]]:
            st = probe(p, timeout=0.5)
            if st is None:
                continue
            self.port = p
            pid = self._read_pid()
            self.server_pid = pid if pid and is_our_server(pid) else None
            self.attached_foreign = self.server_pid is None
            who = ("started by a launcher earlier, so Stop can stop it" if self.server_pid
                   else "started from a terminal, so Stop will leave it running")
            self.info(f"lightsaber {st.get('version')} is already running on port {p} ({who})")
            self.post("tail", None)
            return
        self.attached_foreign = False
        if not VENV_PY.exists():
            raise RuntimeError(f"no virtualenv at {VENV_PY.parent.parent}: run\n"
                               f"  python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt\n"
                               f"in {ROOT}")
        port = next((p for p in [self.want_port, *PORTS] if port_free(p)), None)
        if port is None:
            raise RuntimeError(f"ports {PORTS.start}-{PORTS.stop - 1} are all in use; start with --port")
        if port != self.want_port:
            self.info(f"port {self.want_port} is taken by another app; using {port}")
        self.port = port
        self._spawn()
        self._wait_ready()

    def _spawn(self) -> None:
        self.post("status", f"starting the engine on port {self.port}…")
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        if self.log_file.exists():
            self.log_file.replace(self.log_file.with_suffix(".log.1"))  # the previous run's log
        log = open(self.log_file, "ab")
        # Unbuffered, or run.py's prints sit in a 4KB buffer and the log looks frozen at start-up.
        env = {**os.environ, "PYTHONUNBUFFERED": "1"}
        cmd = [str(VENV_PY), "run.py", "--web", "--web-port", str(self.port)]
        self.server = subprocess.Popen(
            cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, start_new_session=True)
        log.close()
        self.server_pid = self.server.pid
        self.pid_file.write_text(str(self.server.pid))
        self.post("tail", None)

    def _wait_ready(self) -> None:
        self.post("status", "waiting for the server to answer…")
        until = time.monotonic() + START_TIMEOUT_S
        while time.monotonic() < until:
            if self.server is not None and self.server.poll() is not None:
                raise RuntimeError(f"the server stopped at start-up (exit {self.server.returncode}); "
                                   f"see the log below")
            if probe(self.port, timeout=1.0):
                return
            time.sleep(0.25)
        raise RuntimeError(f"the server didn't answer within {START_TIMEOUT_S} s; see the log below")

    def _read_pid(self) -> int | None:
        try:
            return int(self.pid_file.read_text().strip())
        except (OSError, ValueError):
            return None

    # -- windows --

    def open_editor(self) -> None:
        """The same code as `run.py --open`. Its prints land in this window's log, because
        main() points sys.stdout at it."""
        try:
            sys.path.insert(0, str(ROOT))
            from lightsaber.browser import open_editor
        except Exception as err:
            self.info(f"couldn't load lightsaber/browser.py ({err}); opening the default browser")
            webbrowser.open(self.base)
            return
        self.post("status", "opening the editor…")
        open_editor(self.gpu, self.port)

    def close_chrome(self) -> None:
        try:
            from lightsaber.browser import PROFILE_DIR
        except Exception:
            return
        pids = chrome_pids(PROFILE_DIR)
        if pids:
            self.info("closing the lightsaber Chrome (editor and outputs)")
            stop_pids(pids, 4)

    # -- status, restart and stop --

    def status(self) -> dict | None:
        return probe(self.port, timeout=1.0)

    def _stop_server(self) -> None:
        pid = self.server_pid
        if pid is None or not alive(pid):
            return
        self.post("status", "stopping the server…")
        # SIGTERM: aiohttp's run_app exits cleanly and run.py's finally stops the engine.
        stop_pids([pid], STOP_TIMEOUT_S)
        if self.server is not None:
            try:
                self.server.wait(1)  # reap it
            except subprocess.TimeoutExpired:
                pass
        try:
            self.pid_file.unlink()
        except OSError:
            pass
        self.info("server stopped")

    def restart(self) -> None:
        """For a Python change. Chrome is left alone: editor and outputs reconnect on their own."""
        with self.lock:
            if not self.owns_server():
                self.info("this server wasn't started by a launcher; restart it where it was started")
                return
            self.ready.clear()
            self.post("busy", True)
            self.stopping.set()
            self._stop_server()
            self.stopping.clear()
            try:
                self._spawn()
                self._wait_ready()
            except Exception as err:
                self.post("error", str(err))
                return
            self.ready.set()
            self.post("ready", None)
            self.info("server restarted; the editor and outputs reconnect by themselves")

    def stop(self, then_quit: bool) -> None:
        """Close the lightsaber Chrome and stop the server — unless the server is someone
        else's (a terminal), in which case only the launcher goes."""
        with self.lock:
            self.stopping.set()
            self.ready.clear()
            if self.owns_server():
                self.close_chrome()
                self._stop_server()
            else:
                self.info(f"left the server on port {self.port} running (a launcher didn't start it)")
        self.post("quit" if then_quit else "stopped", None)


# ---- the window --------------------------------------------------------------------------


class _QueueWriter:
    """sys.stdout for the launcher process: browser.py reports by print()."""

    def __init__(self, post):
        self.post, self.buf = post, ""

    def write(self, s: str) -> int:
        self.buf += s
        while "\n" in self.buf:
            line, self.buf = self.buf.split("\n", 1)
            self.post("log", line)
        return len(s)

    def flush(self) -> None:
        pass


def run_window(args) -> int:
    try:
        import tkinter as tk
        from tkinter import messagebox, ttk
    except Exception:
        print("tkinter is missing (sudo apt install python3-tk); use run.py instead", file=sys.stderr)
        return 1
    try:
        root = tk.Tk(className="lightsaber")  # WM_CLASS Lightsaber, matched by the menu entry
    except Exception as err:
        print(f"no display for the launcher window ({err}); use run.py instead", file=sys.stderr)
        return 1

    events: queue.Queue = queue.Queue()
    post = lambda kind, payload: events.put((kind, payload))  # noqa: E731
    sys.stdout = _QueueWriter(post)
    app = Launcher(args.port, args.gpu, post)

    root.title("lightsaber")
    root.minsize(600, 380)
    try:
        root.iconphoto(True, tk.PhotoImage(file=str(ICON)))
    except Exception:
        pass
    frm = ttk.Frame(root, padding=16)
    frm.pack(fill="both", expand=True)

    ttk.Label(frm, text="lightsaber", font=("TkDefaultFont", 14, "bold")).pack(anchor="w")
    link = ttk.Label(frm, text="", foreground="#0a58ca", cursor="hand2")
    link.pack(anchor="w")
    link.bind("<Button-1>", lambda _e: webbrowser.open(app.base))
    status = ttk.Label(frm, text="starting…", foreground="#555", wraplength=680, justify="left")
    status.pack(anchor="w", pady=(8, 0))
    # The "loading" part: moves while anything is starting, gone once it answers.
    bar = ttk.Progressbar(frm, mode="indeterminate", length=240)

    row = ttk.Frame(frm)
    row.pack(anchor="w", pady=(12, 0))

    def job(fn, *a):
        threading.Thread(target=fn, args=a, daemon=True).start()

    editor_btn = ttk.Button(row, text="Open editor", state="disabled", command=lambda: job(app.open_editor))
    editor_btn.pack(side="left", padx=(0, 6))
    restart_btn = ttk.Button(row, text="Restart server", state="disabled", command=lambda: job(app.restart))
    restart_btn.pack(side="left", padx=(0, 6))
    start_btn = ttk.Button(row, text="Start", command=lambda: (start_btn.configure(state="disabled"),
                                                               job(app.start, not args.no_editor)))
    stop_btn = ttk.Button(row, text="Stop", state="disabled", command=lambda: ask_stop(False))
    stop_btn.pack(side="left", padx=(12, 0))

    log_label = ttk.Label(frm, text="Server log", foreground="#555")
    log_label.pack(anchor="w", pady=(14, 2))
    box = ttk.Frame(frm)
    box.pack(fill="both", expand=True)
    log = tk.Text(box, height=14, width=100, wrap="none", state="disabled", font=("TkFixedFont", 9),
                  background="#0b0d10", foreground="#c8ccd2", borderwidth=0)
    scroll = ttk.Scrollbar(box, command=log.yview)
    log.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    log.pack(side="left", fill="both", expand=True)

    def add_log(line: str) -> None:
        at_end = log.yview()[1] >= 0.999
        log.configure(state="normal")
        log.insert("end", line + "\n")
        extra = int(log.index("end-1c").split(".")[0]) - LOG_LINES
        if extra > 0:
            log.delete("1.0", f"{extra + 1}.0")
        log.configure(state="disabled")
        if at_end:
            log.see("end")

    def set_busy(on: bool) -> None:
        if on:
            bar.pack(anchor="w", pady=(6, 0), after=status)
            bar.start(12)
        else:
            bar.stop()
            bar.pack_forget()

    tail = {"on": False, "file": None, "pos": 0, "rest": b""}
    last_status = {"at": 0.0, "busy": False}
    quitting = {"on": False}

    def poll_status():
        st = app.status()
        if st is not None:
            post("status", summary(st))
        elif not app.stopping.is_set():
            dead = app.server_pid is not None and not alive(app.server_pid)
            post("error" if dead else "status",
                 "the server stopped — see the log; Restart server starts it again" if dead
                 else "server not answering")
        last_status["busy"] = False

    def ask_stop(then_quit: bool):
        """Stopping takes the projectors dark, so it is never a side effect of a click that
        might have meant something else."""
        if quitting["on"]:
            return
        if app.owns_server():
            msg = ("Stop lightsaber? This closes the editor and every output window, so the "
                   "projectors go dark.")
            if then_quit:
                choice = messagebox.askyesnocancel(
                    "lightsaber", msg + "\n\nYes: stop it.   No: close only this window and "
                    "leave lightsaber running.", parent=root)
                if choice is None:
                    return
                if choice is False:
                    root.destroy()
                    return
            elif not messagebox.askokcancel("lightsaber", msg, parent=root):
                return
        elif then_quit:
            root.destroy()
            return
        quitting["on"] = then_quit
        for b in (editor_btn, restart_btn, stop_btn):
            b.configure(state="disabled")
        set_busy(True)
        job(app.stop, then_quit)

    def pump():
        try:
            while True:
                kind, payload = events.get_nowait()
                if kind == "log":
                    add_log(payload)
                elif kind == "status":
                    status.configure(text=payload, foreground="#555")
                elif kind == "error":
                    status.configure(text=payload, foreground="#b00020")
                    add_log(f"[launcher] {payload}")
                    set_busy(False)
                    if app.server_pid is None or not alive(app.server_pid):
                        stop_btn.pack_forget()
                        start_btn.configure(state="normal")
                        start_btn.pack(side="left", padx=(12, 0))
                    restart_btn.configure(state="normal" if app.owns_server() else "disabled")
                elif kind == "busy":
                    set_busy(bool(payload))
                elif kind == "ready":
                    set_busy(False)
                    link.configure(text=app.base)
                    start_btn.pack_forget()
                    stop_btn.pack(side="left", padx=(12, 0))
                    editor_btn.configure(state="normal")
                    stop_btn.configure(state="normal")
                    restart_btn.configure(state="normal" if app.owns_server() else "disabled")
                    log_label.configure(text=f"Server log ({app.log_file})"
                                        if app.owns_server() else
                                        "Server log (this server writes to its own terminal)")
                elif kind == "tail":
                    if tail["file"] != app.log_file:
                        tail.update(file=app.log_file, pos=0, rest=b"")
                    tail["on"] = app.owns_server()
                elif kind == "stopped":
                    set_busy(False)
                    status.configure(text="stopped", foreground="#555")
                    stop_btn.pack_forget()
                    start_btn.configure(state="normal")
                    start_btn.pack(side="left", padx=(12, 0))
                elif kind == "quit":
                    root.destroy()
                    return
        except queue.Empty:
            pass
        if tail["on"] and tail["file"] is not None:
            # The server's own log file, read on from where we left off. A restart rotates it,
            # which shows up as the file being shorter than our position.
            try:
                if tail["file"].stat().st_size < tail["pos"]:
                    tail.update(pos=0, rest=b"")
                with open(tail["file"], "rb") as f:
                    f.seek(tail["pos"])
                    chunk = f.read(256 * 1024)
                    tail["pos"] += len(chunk)
                lines = (tail["rest"] + chunk).split(b"\n")
                tail["rest"] = lines.pop()
                for ln in lines:
                    add_log(ln.decode(errors="replace").rstrip("\r"))
            except OSError:
                pass
        now = time.monotonic()
        if (app.ready.is_set() and not quitting["on"] and not last_status["busy"]
                and now - last_status["at"] >= STATUS_EVERY_S):
            last_status["at"] = now
            last_status["busy"] = True
            job(poll_status)
        root.after(POLL_MS, pump)

    root.protocol("WM_DELETE_WINDOW", lambda: ask_stop(True))
    # Ctrl+C in a terminal that started the launcher closes only the launcher: the show stays up.
    signal.signal(signal.SIGINT, lambda *_: root.after(0, root.destroy))
    job(app.start, not args.no_editor)
    root.after(POLL_MS, pump)
    root.mainloop()
    return 0


def install_desktop_entry() -> int:
    """A menu entry: ~/.local/share/applications/lightsaber.desktop, run with the repo's venv."""
    if not sys.platform.startswith("linux"):
        print("--install writes a Linux desktop entry; elsewhere, make a shortcut to this script")
        return 1
    apps = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    entry = apps / "lightsaber.desktop"
    py = VENV_PY if VENV_PY.exists() else Path(sys.executable)
    entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=lightsaber\n"
        "Comment=Projection mapping and VJ toolkit: server, editor and outputs\n"
        f'Exec="{py}" "{Path(__file__).resolve()}"\n'
        f"Path={ROOT}\n"
        f"Icon={ICON}\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Video;\n"
        "StartupWMClass=Lightsaber\n"
    )
    print(f"wrote {entry}: lightsaber is now in the applications menu")
    return 0


def uninstall_desktop_entry() -> int:
    entry = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "applications" / "lightsaber.desktop"
    try:
        entry.unlink()
        print(f"removed {entry}")
    except FileNotFoundError:
        print("no menu entry to remove")
    return 0


def main() -> int:
    if not sys.platform.startswith("linux"):
        print("the launcher reads /proc to find its server and Chrome, so it is Linux only; "
              "use run.py", file=sys.stderr)
        return 1
    p = argparse.ArgumentParser(description="Start lightsaber's server and editor, with a Stop.")
    p.add_argument("--port", type=int, default=8080,
                   help="port to start on (default 8080; the next free one if it's taken)")
    p.add_argument("--gpu", choices=("default", "nvidia"), default="default",
                   help="the editor Chrome's GPU, as run.py --open (default: default — see "
                        "lightsaber/browser.py for why nvidia falls back under Wayland)")
    p.add_argument("--no-editor", action="store_true", help="don't open the editor at start")
    p.add_argument("--install", action="store_true", help="add a menu entry and exit")
    p.add_argument("--uninstall", action="store_true", help="remove the menu entry and exit")
    args = p.parse_args()
    if args.install:
        return install_desktop_entry()
    if args.uninstall:
        return uninstall_desktop_entry()
    return run_window(args)


if __name__ == "__main__":
    sys.exit(main())
