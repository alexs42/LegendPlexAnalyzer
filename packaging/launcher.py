"""Desktop entry point. Start with the bundled interpreter, -I and -B."""
from __future__ import annotations

import contextlib
import errno
import logging
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

HERE = Path(__file__).resolve().parent
NAME = "LegendPlex Analyzer"
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))  # -I excludes even the directory containing this script
    sys.modules["launcher"] = sys.modules[__name__]


def environment():
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[key] = "1"
    os.environ["MPLBACKEND"] = "Agg"
    os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
    prefix = Path(sys.base_prefix)
    directory, version = ("tcl", "8.6") if os.name == "nt" else ("lib", "9.0")
    os.environ.pop("TCLLIBPATH", None)
    for library in ("tcl", "tk"):
        folder = prefix / directory / (library + version)
        if folder.is_dir():
            os.environ[library.upper() + "_LIBRARY"] = str(folder)


def local_dir():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "legendplex-analyzer"
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/LegendPlex Analyzer"
    return Path.home() / ".local/state/legendplex-analyzer"


def prepare_log(folder):
    try:
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        stream = (folder / "launcher.log").open("a", encoding="utf-8", buffering=1)
    except OSError:
        stream = tempfile.NamedTemporaryFile(prefix="LegendPlex-", suffix=".log", mode="w",
                                             delete=False, encoding="utf-8")
    # pythonw has no standard output or error streams. Several packages expect both.
    sys.stdout = sys.stderr = stream
    logging.basicConfig(stream=stream, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s",
                        force=True)
    return Path(stream.name)


class Instance:
    """One OS-owned lock per user. Empty request files only ask the owner to open its browser.

    There is no second network service. No address, code, port, token or caller-controlled
    command passes between launches. The OS releases the lock even after a crash.
    """
    def __init__(self, folder):
        self.folder = folder
        self.lock = None

    def acquire(self):
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        f = (self.folder / "instance.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            f.close()
            if e.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            return False
        self.lock = f
        return True

    def first(self):
        if self.acquire():
            return True
        # Cover the race where a previous instance was just finishing its shutdown.
        req = self.folder / ("open-" + secrets.token_hex(12))
        req.touch(mode=0o600, exist_ok=False)
        for _ in range(50):
            if not req.exists():
                return False
            if self.acquire():
                req.unlink(missing_ok=True)
                return True
            time.sleep(.04)
        # Its startup (or shutdown) may still be in progress. Keep the request queued.
        return False

    def requests(self):
        for path in self.folder.glob("open-" + "?" * 24):
            try:
                path.unlink()
            except FileNotFoundError:
                continue
            yield None

    def close(self):
        if self.lock:
            self.lock.close()
            self.lock = None


class LocalServer(threading.Thread):
    """Keep Tk on the main thread. Hand the bound socket directly to Uvicorn."""
    def __init__(self, port=None, sessions=None):
        super().__init__(name="local-server", daemon=False)
        self.port = port
        self.sessions = sessions
        self.server = None
        self.app = None
        self.stopping = threading.Event()
        self.error = None

    def run(self):
        try:
            import uvicorn
            from legendplex_analyzer.server.app import DEFAULT_PORT, bind, config_dir, create_app
            os.environ.setdefault("LEGENDPLEX_ANALYZER_CONFIG", str(config_dir()))
            with bind(DEFAULT_PORT if self.port is None else self.port) as sock:
                sock.set_inheritable(False)
                self.port = sock.getsockname()[1]
                self.app = create_app(self.sessions, port=self.port)
                cfg = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, workers=1,
                                     log_config=None, access_log=False, http="h11", ws="none",
                                     lifespan="off", proxy_headers=False, server_header=False,
                                     date_header=False, timeout_graceful_shutdown=15)
                self.server = uvicorn.Server(cfg)
                if self.stopping.is_set():
                    return
                self.server.run(sockets=[sock])
            if not self.stopping.is_set():
                raise RuntimeError("The local service exited unexpectedly.")
            # No more HTTP requests. Wait for plate workers and the application's autosaves.
            for session in list(self.app.state.sessions._open.values()):
                if session.thread:
                    session.thread.join()
                if session.intervals_pending:
                    session.wait_complete()
                if not session._saver.flush(timeout=90):
                    raise TimeoutError("An analysis is taking too long to save.")
                if session.progress.message.startswith("The session could not be saved"):
                    raise OSError(session.progress.message)
        except BaseException as exc:  # Uvicorn can raise SystemExit on startup failure
            logging.exception("Local service failed")
            self.error = exc

    @property
    def ready(self):
        return self.is_alive() and self.server and self.server.started and not self.stopping.is_set()

    def address(self):
        if not self.ready:
            raise RuntimeError("The application is still starting.")
        code = self.app.state.security.new_code()
        return f"http://127.0.0.1:{self.port}/#code={code}"

    def stop(self):
        self.stopping.set()
        if self.server:
            self.server.should_exit = True

    def wait_ready(self, timeout=180):
        end = time.monotonic() + timeout
        while not self.ready:
            if self.error:
                raise RuntimeError("The application could not start.") from self.error
            if not self.is_alive() or time.monotonic() > end:
                raise TimeoutError("The application did not start in time.")
            time.sleep(.05)


def browse(url):
    if os.name == "nt":
        os.startfile(url)
        return True
    if sys.platform == "darwin":
        return subprocess.run(["/usr/bin/open", url], stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    import webbrowser
    return webbrowser.open(url, new=2)


def problem(exc, log, closing=False):
    if closing:
        detail = "An analysis may not have been saved. Keep the original files and contact the lab."
    elif isinstance(exc, (PermissionError, FileExistsError, NotADirectoryError)):
        detail = "The app could not use a folder. Check that you can save files in your account."
    elif isinstance(exc, (ImportError, FileNotFoundError)):
        detail = "Some program files could not be loaded. Extract a fresh copy of the whole app."
    elif isinstance(exc, OSError) and "127.0.0.1" in str(exc):
        detail = "The app could not open a local connection. Ask your IT team for help."
    else:
        detail = "Quit and try again with a fresh copy of the app. If this continues, contact the lab."
    return f"{detail}\n\nLog file\n{log}"


class Window:
    def __init__(self, root, instance, log, opener=browse, server=None):
        import tkinter as tk
        from tkinter import ttk, font
        self.root, self.instance, self.log, self.opener = root, instance, log, opener
        self.service = server or LocalServer()
        self.running = self.closing = self.failed = False
        root.title(NAME)
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.quit)
        if sys.platform == "darwin":
            root.createcommand("::tk::mac::Quit", self.quit)
            root.createcommand("::tk::mac::ReopenApplication", self.reopen)
        box = ttk.Frame(root, padding=(24, 20))
        box.grid()
        self.icon = tk.PhotoImage(file=str(HERE / "mark.png"))
        if sys.platform != "darwin":
            root.iconphoto(True, self.icon)
        ttk.Label(box, image=self.icon).grid(row=0, column=0, padx=(0, 12))
        self.title_font = font.nametofont("TkDefaultFont").copy()
        self.title_font.configure(size=16, weight="bold")
        ttk.Label(box, text=NAME, font=self.title_font).grid(row=0, column=1, sticky="w")
        self.state = tk.StringVar(value="Starting…")
        self.detail = tk.StringVar(value="Your browser will open automatically.")
        ttk.Separator(box).grid(row=1, columnspan=2, sticky="ew", pady=14)
        ttk.Label(box, textvariable=self.state, font="TkHeadingFont").grid(row=2, columnspan=2, sticky="w")
        ttk.Label(box, textvariable=self.detail, wraplength=360, justify="left").grid(
            row=3, columnspan=2, sticky="w", pady=(6, 18))
        actions = ttk.Frame(box)
        actions.grid(row=4, columnspan=2, sticky="ew")
        self.open_button = ttk.Button(actions, text="Open in browser", command=self.open, state="disabled")
        self.open_button.pack(side="left")
        self.quit_button = ttk.Button(actions, text="Quit", command=self.quit)
        self.quit_button.pack(side="right")
        self.service.start()
        root.after(60, self.poll)

    def reopen(self):
        self.root.deiconify()
        self.root.lift()
        if self.running and not self.closing:
            self.open()

    def open(self):
        if not self.service.ready:
            return
        try:
            if self.opener(self.service.address()):
                self.detail.set("Keep this window open while you work.")
                return
        except Exception:
            pass  # Browser exceptions can include an access code. Never log them.
        self.detail.set("Could not open the browser. Check your default browser and try again.")

    def quit(self):
        if self.failed:
            self.root.destroy()
            return
        self.closing = True
        self.state.set("Stopping…")
        self.detail.set("Waiting for any analysis and saving to finish.")
        self.open_button.configure(state="disabled")
        self.quit_button.configure(state="disabled")
        self.service.stop()

    def poll(self):
        if not self.service.is_alive():
            if self.closing and not self.service.error:
                self.root.destroy()
            else:
                self.fail(self.service.error)
            return
        if not self.closing and self.service.ready:
            if not self.running:
                self.running = True
                self.state.set("Running")
                self.open_button.configure(state="normal")
                self.open()
            for _ in self.instance.requests():
                self.reopen()
        self.root.after(125, self.poll)

    def fail(self, error):
        self.failed = True
        self.state.set("Check your analysis" if self.closing else "Could not start" if not self.running else "Stopped")
        self.detail.set(problem(error, self.log, self.closing))
        self.open_button.configure(state="disabled")
        self.quit_button.configure(state="normal")
        self.instance.close()


def alert(message):
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, NAME, 0x10)
    elif sys.platform == "darwin":
        script = 'on run a\ndisplay alert "LegendPlex Analyzer" message (item 1 of a) as critical\nend run'
        subprocess.run(["/usr/bin/osascript", "-e", script, message])


def main():
    environment()
    folder = local_dir()
    log = prepare_log(folder)
    test = "--selftest" in sys.argv[1:]
    instance = Instance(folder)
    view = None
    try:
        if test:
            import selftest
            return selftest.run(folder)
        if not instance.first():
            return 0
        import tkinter as tk
        root = tk.Tk(className="LegendPlexAnalyzer")
        view = Window(root, instance, log)
        root.mainloop()
        return int(view.failed)
    except BaseException as exc:
        logging.exception("Desktop startup failed")
        if not test:
            alert(problem(exc, log))
        return 1
    finally:
        if view:
            view.service.stop()
            view.service.join()
        instance.close()


if __name__ == "__main__":
    raise SystemExit(main())
