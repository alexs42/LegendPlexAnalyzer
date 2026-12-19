"""Only the rig's loopback endpoint is used for live inference."""
import json
from pathlib import Path
import re
import time

from playwright.sync_api import expect

from assistant_ui import settings

HOST = "127.0.0.1:18010"


def model(w, root, env):
    w.open(root / "plates/single kit")
    settings(w, HOST, True)
    w.button("Check this model")
    w.loc(".check-box").wait_for(timeout=30000)
    end = time.monotonic() + 3000
    last = ""
    while time.monotonic() < end:
        w.check()
        text = w.loc(".check-box").inner_text()
        if last != text:
            print(text, flush=True)
            last = text
        assert not w.loc(".check-box .error-text").count(), text
        if w.loc(".check-box p").count() >= 5:
            break
        w.p.wait_for_timeout(2000)
    progress = re.search(r"(\d+) / (\d+)", last)
    assert progress and progress[1] == progress[2] == "92", last
    w.click(".assist-settings details summary", timeout=30000)
    expect(w.loc(".assist-settings details p").first).to_contain_text("defects found")
    expect(w.loc(".ah-check")).to_contain_text("defects found", timeout=30000)
    w.step("completed")
    file, = (Path(env["LEGENDPLEX_ANALYZER_CONFIG"]) / "model_check").glob("*.json")
    data = json.loads(file.read_text(encoding="utf-8"))
    (w.out / "result.json").write_bytes(file.read_bytes())
    assert set(data["details"]) == {"rules", "facts", "images", "swapped"}
    assert all(data["summary"][key]["text"] in last for key in data["details"]), last
    assert sum(map(len, data["details"].values())) == int(progress[1])
    assert all(not d["error"] for items in data["details"].values() for d in items), file
    return dict(progress=last, stored=file.name, model=data["model"])


def fcs_only(w, root, env):
    import shutil
    folder = Path(env["USERPROFILE"]) / "Single kit FCS only Ω"
    folder.mkdir()
    for f in (root / "plates/single kit").glob("*.fcs"):
        shutil.copyfile(f, folder / f.name)
    assert len(list(folder.iterdir())) == 96
    w.open(folder)


def scripted(w, root, env):
    from assistant_ui import scripted_setup
    fcs_only(w, root, env)
    scripted_setup(w, env)


def conversation(w, root, env):
    from assistant_ui import setup_and_check
    fcs_only(w, root, env)
    settings(w, HOST, True)
    with w.p.expect_response(lambda r: r.request.method == "PUT" and r.url.endswith("/assistant/config")):
        w.button("Save and switch on")
    w.button("Back to the answers")
    return setup_and_check(w)


def outside(w, root, env):
    from assistant_ui import review_outside
    w.open(root / "plates/single kit")
    review_outside(w, env)


def suggestions(w, root, env):
    from assistant_ui import suggestions as exercise
    w.open()
    exercise(w, env)
