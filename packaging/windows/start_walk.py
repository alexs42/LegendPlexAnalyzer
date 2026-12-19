"""Windows filesystem cases use only the synthetic home and the rig's simulated plates."""
from contextlib import contextmanager
import ctypes
from pathlib import Path
import os
import string

from playwright.sync_api import expect
from interface_walk import back, browse, demonstration, drop_and_reopen, session


def home_for(env):
    home = Path(env["USERPROFILE"])
    (home / "Žluťoučký test").mkdir(exist_ok=True)
    return home


@contextmanager
def test_drive(home):
    # Give the rig a drive root. Never enumerate the contents of a real drive.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    define = kernel.DefineDosDeviceW
    define.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p]
    used = kernel.GetLogicalDrives()
    assert used
    drive = next(c + ":" for c in reversed(string.ascii_uppercase[4:]) if not used & (1 << (ord(c) - 65)))
    target = str(home)
    if not define(8, drive, target):  # no shell notification
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        assert os.path.samefile(drive + "\\", target)
        yield drive + "\\"
    finally:
        if not define(8 | 2 | 4, drive, target):  # remove this exact mapping only
            raise ctypes.WinError(ctypes.get_last_error())


def walk(w, root, env):
    browse(w, home_for(env))
    demonstration(w, root / "plates/demo plate")


def folders(w, root, env):
    home = home_for(env)
    with test_drive(home) as drive:
        w.click(".path-row [type=button]")
        expect(w.loc(".folder-roots option", has_text="Drive " + drive[:2])).to_have_count(1)
        w.select(".folder-roots", drive)
        expect(w.loc("#folder-path")).to_have_value(drive)
        expect(w.loc(".browser-head button")).to_have_count(0)
        w.step("drive")
        w.click(".folder-row:has-text('Žluťoučký test')")
        expect(w.loc(".here")).to_contain_text("Žluťoučký")
        w.click(".browser-head button")
        expect(w.loc("#folder-path")).to_have_value(drive)
        w.select(".folder-roots", str(home))
        expect(w.loc("#folder-path")).to_have_value(str(home))
    plate_root = root / "plates"
    opened = []
    for name in ("demo plate", "single kit", "mix of four"):
        path = plate_root / name
        w.open(path.as_posix() if name == "demo plate" else str(path) + "\\" if name == "single kit" else path)
        opened.append(session(w))
        expect(w.loc(".map-well")).to_have_count(96)
        w.step(name)
        back(w)
    dropped = drop_and_reopen(w, plate_root / "single kit", env)
    assert dropped not in opened
    return {"opened": opened, "dropped": dropped, "drive": drive}


def reopen(w, root, env):
    w.click(".recent-row >> nth=0")
    sid = session(w)
    w.step("after-restart")
    return {"reopened": sid}
