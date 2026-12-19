"""Desktop integration test. Only the browser handoff is captured. No access codes are printed."""
from pathlib import Path
import os
import socket
import subprocess
import sys
import tempfile
import time

desktop = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(desktop))
import launcher

launcher.environment()
import httpx


def expect(condition, detail):
    if not condition:
        raise AssertionError(detail)


def wait_until(condition, root=None, timeout=120):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError("Timed out waiting for launcher")
        if root:
            root.update()
        time.sleep(.03)


def check_address(url, token=None):
    origin, code = url.split("/#code=")
    expect(origin.startswith("http://127.0.0.1:") and len(code) == 24, "Expected one-use address")
    with httpx.Client(base_url=origin, trust_env=False) as client:
        expect(client.get("/").status_code == 200, "Missing browser page")
        expect(client.get("/api/health").status_code == 401, "Access was not protected")
        expect(client.post("/api/access", json={"code": code}, headers={"Origin": "https://invalid.example"}
                           ).status_code == 403, "Other origin accepted")
        expect(client.post("/api/access", json={"code": code}, headers={"Host": "invalid.example"}
                           ).status_code == 403, "Other host accepted")
        result = client.post("/api/access", json={"code": code}, headers={"Origin": origin})
        expect(result.status_code == 200, "Valid code refused")
        expect(client.post("/api/access", json={"code": code}).status_code == 403, "Reused code accepted")
        key = result.json()["token"]
        expect(not token or key == token, "A different server was started")
        expect(key not in url, "Exposed session token")
        health = client.get("/api/health", headers={"X-LPA-Token": key}).json()
        expect(health["ok"] and not health["assistant_error"], "Health check failed")
        expect(Path(health["sessions_folder"]) == Path(os.environ["LEGENDPLEX_ANALYZER_SESSIONS"]),
               "Unexpected session location")
        return key


def test(home, tk):
    from legendplex_analyzer.assistant import settings
    from legendplex_analyzer.assistant.providers import OpenRouterProvider, ProviderError
    fresh = settings.load()
    expect(not fresh["enabled"] and not fresh["openai_compatible"]["url"], "Configured Assistant")
    expect(not OpenRouterProvider().base_url, "Configured service address")
    try:
        OpenRouterProvider({"url": "https://invalid.example/api/v1"})
    except ProviderError:
        pass
    else:
        raise AssertionError("Incorrect service origin accepted")
    folder = launcher.local_dir()
    log = launcher.prepare_log(folder)
    requests = []
    root = None
    instance = launcher.Instance(folder)
    expect(instance.first(), "Could not become first instance")
    controller = launcher.LocalServer()
    try:
        def handoff(url):
            requests.append(url)
            return True

        if tk:
            root = tk.Tk()
            root.withdraw()
            if os.name == "nt":
                # Keep the test off the operator's desktop even during the second launch.
                root.deiconify = root.withdraw
            view = launcher.Window(root, instance, log, handoff, controller)
            expect(view.state.get().startswith("Starting"), "Starting state")
            wait_until(lambda: requests or view.failed, root)
            expect(view.state.get() == "Running", "Running state")
            view.open_button.invoke()
        else:
            controller.start()
            controller.wait_ready()
            handoff(controller.address())
            handoff(controller.address())
        token = check_address(requests[0])
        check_address(requests[1], token)
        python = Path(sys.executable).with_name("pythonw.exe") if os.name == "nt" else sys.executable
        second = subprocess.Popen([python, "-I", "-B", str(desktop / "launcher.py")],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if root:
                wait_until(lambda: len(requests) == 3, root, timeout=20)
            else:
                def poll():
                    for _ in instance.requests():
                        handoff(controller.address())
                    return len(requests) == 3
                wait_until(poll, timeout=20)
            expect(second.wait(timeout=15) == 0, "Second launch failed")
        finally:
            if second.poll() is None:
                second.terminate()
                second.wait()
        check_address(requests[2], token)
        expect(len(set(requests)) == 3, "Duplicate address")
        if root:
            view.quit_button.invoke()
            root.mainloop()
            expect(not view.failed, "Quit failed")
    finally:
        controller.stop()
        if controller.ident:
            controller.join()
        instance.close()
    expect(not controller.error, "Shutdown error")
    with socket.socket() as probe:
        expect(probe.connect_ex(("127.0.0.1", controller.port)) != 0, "Still listening after Quit")
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        service = launcher.LocalServer(port=port)
        try:
            expect(instance.first(), "Instance lock was not released")
            if root:
                window = tk.Tk()
                window.withdraw()
                view = launcher.Window(window, instance, log, handoff, service)
                wait_until(lambda: len(requests) == 4, window)
                # Invoke the actual window manager close callback.
                window.tk.call(window.protocol("WM_DELETE_WINDOW"))
                window.mainloop()
            else:
                service.start()
                service.wait_ready()
                check_address(service.address())
            expect(service.port != port and service.port, "Occupied port was not avoided")
        finally:
            service.stop()
            if service.ident:
                service.join()
            instance.close()
        expect(not service.error, "Fallback service failed")
    bad = home / "file-not-folder"
    bad.touch()
    failed = launcher.LocalServer(sessions=bad)
    try:
        if root:
            expect(instance.first(), "Failed to start test instance")
            window = tk.Tk()
            window.withdraw()
            view = launcher.Window(window, instance, log, handoff, failed)
            wait_until(lambda: view.failed, window)
            expect("Could not start" in view.state.get() and str(log) in view.detail.get(), "Error not shown")
            view.quit_button.invoke()
        else:
            failed.start()
            failed.join()
            expect(str(log) in launcher.problem(failed.error, log), "Missing log location")
        expect(isinstance(failed.error, FileExistsError), "Missing startup failure")
    finally:
        failed.stop()
        if failed.ident:
            failed.join()
        instance.close()
    content = log.read_text()
    expect("FileExistsError" in content, "Missing diagnostics")
    expect(token not in content and all(r.split("#code=")[-1] not in content for r in requests),
           "Leaked credential in logs")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="controls-") as temp:
        home = Path(temp)
        os.environ.update(HOME=temp, LEGENDPLEX_ANALYZER_SESSIONS=str(home / "sessions"),
                          LEGENDPLEX_ANALYZER_CONFIG=str(home / "config"), MPLCONFIGDIR=str(home / "plots"))
        if os.name == "nt" or os.environ.get("DISPLAY"):
            import tkinter
            gui = tkinter
        else:
            gui = None
        out = sys.stdout
        try:
            test(home, gui)
        except BaseException:
            import traceback
            traceback.print_exc(file=out)
            sys.exit(1)
        print("PASS launcher, browser capture, access control, second process, Quit, busy port, failed start."
              + (" Tk buttons and window close exercised." if gui else " Headless, Tk controls skipped."), file=out)
