"""Shared by the pytest Chromium walk and the Windows Edge runner. No application imports."""
from contextlib import contextmanager
import csv
import io
import json
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
import time
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

from playwright.sync_api import expect


@contextmanager
def server(python, cwd, out, env):
    log = out / "server.log"
    with log.open("wb") as stream:
        proc = subprocess.Popen([python, "-B", "-X", "utf8", "-u", "-m", "legendplex_analyzer", "serve",
                                 "--port", "8771", "--no-browser", "--sessions", env["LEGENDPLEX_ANALYZER_SESSIONS"]],
                                env=env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.STDOUT)
        try:
            for _ in range(900):
                data = log.read_text(encoding="utf-8", errors="replace")
                address = re.search(r"http://127\.0\.0\.1:\d+/#code=\S+", data)
                if address:
                    yield address[0]
                    return
                if proc.poll() is not None:
                    break
                time.sleep(.2)
            raise RuntimeError(data[-2000:] or "Server did not publish an address")
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()


class Walk:
    def __init__(self, browser, out):
        self.out = out
        self.errors = []
        self.controls = set()
        self.actions = []
        self.saved = []
        self.volume_reads = []
        self.context = browser.new_context(viewport={"width": 1580, "height": 1000}, accept_downloads=True)
        self.context.on("page", self.monitor)
        self.context.expose_function("recordWalkControl", self.controls.add)
        self.context.add_init_script("""(() => {
            const record = event => {
                const e = event.target.closest("button,input,select,textarea,a,summary,[role=button],[role=slider]");
                // Playwright's select_option dispatches a synthetic input event.
                if (!e || (!event.isTrusted && !e.matches('select'))) return;
                if (event.type === 'click' && e.matches('input,select,textarea')) return;
                const view = e.closest('.dialog')?.getAttribute('aria-label') ||
                    (e.closest('.assistant') ? 'Assistant' : e.closest('.topbar') ? 'Top bar' :
                    e.closest('.app')?.dataset.step || 'Start');
                const label = e.getAttribute('aria-label') || e.title || e.dataset.field ||
                    e.closest('.export-list li')?.querySelector('b')?.textContent ||
                    e.closest('label')?.firstChild?.textContent || e.innerText || e.getAttribute('class');
                window.recordWalkControl([view, e.localName, label?.trim().slice(0, 80)].join(' / '));
            };
            for (const evt of ['click', 'input']) document.addEventListener(evt, record, true);
        })()""")
        self.context.on("requestfailed", lambda r: self.error(f"{r.failure} {urlsplit(r.url).path}"))
        self.context.on("request", lambda r: self.volume_reads.append(r.post_data_json["texts"])
                        if urlsplit(r.url).path == "/api/numbers" else None)
        self.context.on("response", lambda r: self.error(f"HTTP {r.status} {urlsplit(r.url).path}")
                        if r.status >= 400 else None)
        self.p = self.context.new_page()
        self.p.set_default_timeout(10000)
        self.loc = self.p.locator

    def monitor(self, page):
        page.on("pageerror", lambda e: self.error("pageerror " + str(e)))
        page.on("console", lambda m: self.error("console " + m.text) if m.type == "error" else None)
        page.on("crash", lambda _: self.error("page crash"))

    def error(self, message):
        print(message, flush=True)
        self.errors.append(message)

    def check(self):
        assert not self.errors, self.errors

    def step(self, label):
        self.check()
        print(label, flush=True)
        self.p.screenshot(path=self.out / (label + ".png"), timeout=15000)

    def record(self, action):
        self.check()
        self.actions.append(re.sub(r"^<Locator frame=.*? selector=", "", action).removesuffix(">"))

    def click(self, target, **opts):
        self.record(str(target))
        (self.loc(target) if isinstance(target, str) else target).click(**opts)

    def button(self, name, scope="body", **opts):
        self.click(self.loc(scope).get_by_role("button", name=name, exact=True), **opts)

    def key(self, key):
        self.record("key " + key)
        self.p.keyboard.press(key)

    def fill(self, css, value):
        self.record("fill " + css)
        self.loc(css).fill(str(value))

    def select(self, css, value):
        self.record(f"select {css} {value}")
        self.loc(css).select_option(value)

    def start(self, address):
        self.p.goto(address)
        expect(self.loc("#folder-path")).not_to_have_value("", timeout=60000)
        self.key("Escape")
        self.loc(".opening").wait_for(state="hidden")

    def open(self, path=None):
        if path:
            self.fill("#folder-path", str(path))
            self.click(".path-row [type=submit]", timeout=30000)
        else:
            self.click(".start-demo button")
        self.loc(".app[data-step=plate]").wait_for(timeout=180000)
        self.check()

    def close(self):
        try:
            if sys.exc_info()[0] or self.errors:
                self.p.screenshot(path=self.out / "failure.png", timeout=10000)
                (self.out / "failure.txt").write_text(self.loc("body").inner_text(), encoding="utf-8")
        finally:
            self.context.close()
            (self.out / "walk.json").write_text(json.dumps(dict(actions=self.actions, controls=sorted(self.controls), downloads=self.saved,
                                                               errors=self.errors), indent=2), encoding="utf-8")
            self.check()

    def locator_options(self, css):
        return self.loc(css + " option").evaluate_all("opts => opts.map(o => o.value)")

    def navigate(self, name):
        self.click(f'.steps button[title^="{name}:"]')
        self.loc(f'.app[data-step="{name.lower()}"]').wait_for()

    @contextmanager
    def change(self, route="edits"):
        # Wait for the actual write *and* the revision painted by the client.
        with self.p.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/" + route),
                                    timeout=120000) as reply:
            yield
        response = reply.value
        assert response.ok, response.text()[:500]
        data = response.json()
        if "state" in data:
            self.p.wait_for_function("async rev => (await import('/js/store.js')).state.value.rev === rev",
                                     arg=data["state"]["rev"], timeout=40000)
        self.check()

    def write(self, target):
        with self.change():
            self.click(target)

    def history(self, key=None, redo=False):
        with self.change("redo" if redo else "undo"):
            if key:
                self.key(key)
            else:
                self.button("Redo" if redo else "Undo", ".topbar")

    def upload(self, name, path):
        with self.p.expect_file_chooser() as chosen:
            self.button(name)
        chosen.value.set_files(path)

    def download(self, target):
        with self.p.expect_download(timeout=240000) as upcoming:
            self.click(target)
        item = upcoming.value
        name = item.suggested_filename
        valid_filename(name)
        dest = self.out / "downloads" / str(len(self.saved)) / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        item.save_as(dest)
        raw = dest.read_bytes()
        info = {"name": name, "bytes": len(raw)}
        assert len(raw) > 100, info
        if dest.suffix in (".xlsx", ".zip"):
            with ZipFile(dest) as archive:
                assert not archive.testzip()
                files = archive.namelist()
                if dest.suffix == ".xlsx":
                    check_book(archive)
                else:
                    assert {"report.html", "results.xlsx", "results.csv", "panel.yaml",
                            "session.json", "layout.csv", "README.txt"} <= set(files)
                    for path in files:
                        valid_filename(PureWindowsPath(path).name)
                        assert archive.getinfo(path).file_size > 0
                        if path.endswith(".csv"):
                            check_csv(archive.read(path))
                    with ZipFile(io.BytesIO(archive.read("results.xlsx"))) as book:
                        check_book(book)
        elif dest.suffix == ".csv":
            info.update(check_csv(raw))
        elif dest.suffix == ".html":
            report = self.context.new_page()
            try:
                report.goto(dest.as_uri(), timeout=90000)
                assert len(report.locator("body").inner_text()) > 1000
                assert report.locator("table tr").count() > 10
                assert report.evaluate("Array.from(document.images).every(i => i.naturalWidth > 0)")
            finally:
                report.close()
        elif dest.suffix == ".json":
            assert json.loads(raw)
        elif dest.suffix == ".yaml":
            assert "beads:" in raw.decode("utf-8-sig")
        elif dest.suffix == ".pdf":
            assert raw.startswith(b"%PDF-") and raw.rstrip().endswith(b"%%EOF")
        elif dest.suffix == ".svg":
            from xml.etree import ElementTree
            assert ElementTree.fromstring(raw).tag.endswith("svg")
        elif dest.suffix == ".png":
            assert raw.startswith(b"\x89PNG\r\n\x1a\n") and b"IEND" in raw[-16:]
        else:
            raise AssertionError(name)
        self.saved.append(info)
        self.check()
        return dest


def valid_filename(name):
    assert name and not re.search(r'[<>:"/\\|?*\x00-\x1f]|[ .]$', name), name
    assert not re.fullmatch(r"(?i:con|nul|prn|aux|com[1-9]|lpt[1-9])", name.split(".")[0].rstrip()), name


def check_csv(raw):
    assert raw.startswith(b"\xef\xbb\xbf") and raw.endswith(b"\r\n")
    assert b"\r\r" not in raw
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True))
    assert len(rows) > 1 and len(rows[0]) > 1 and all(len(r) == len(rows[0]) for r in rows)
    assert raw.count(b"\r\n") == len(rows)  # these simulated records have no embedded CRLF
    return dict(rows=len(rows), bom=raw.startswith(b"\xef\xbb\xbf"), crlf=raw.count(b"\r\n"), lf=raw.count(b"\n"))


def check_book(archive):
    assert archive.testzip() is None
    assert "xl/workbook.xml" in archive.namelist()
    assert len(archive.read("xl/worksheets/sheet1.xml")) > 200


def browse(w, home):
    # Establish a populated listing before Browse. Empty directories cannot reproduce the regression.
    w.step("start")
    for selector in (".brand-mark", ".start-lab img"):
        assert w.loc(selector).evaluate("async i => { await i.decode(); return i.naturalWidth > 0 }")
    for size in ("s", "l", "m"):
        w.click(".ts-" + size)
        expect(w.loc(".ts-" + size)).to_have_attribute("aria-pressed", "true")
    for look in ("dark", "light"):
        w.click(f'.topbar [aria-label*="{look} look"]')
        assert w.p.evaluate("localStorage.getItem('lpa-theme')") == look
    expect(w.loc("#folder-path")).to_have_value(str(home))
    w.click(".path-row [type=button]")
    w.loc(".folder-row").first.wait_for()
    w.step("browse")
    w.click(".folder-row:has-text('Žluťoučký test')")
    expect(w.loc("#folder-path")).to_have_value(str(home / "Žluťoučký test"))
    expect(w.loc(".browser-head")).to_contain_text("No FCS files")
    expect(w.loc(".path-row [type=submit]")).to_be_disabled()
    w.click(".browser-head button")
    expect(w.loc("#folder-path")).to_have_value(str(home))
    w.fill("#folder-path", str(home / "missing"))
    w.key("Enter")
    expect(w.loc(".start-error")).to_contain_text("could not be found")
    expect(w.loc(".path-row [type=submit]")).to_be_disabled()
    w.select(".folder-roots", str(home))
    expect(w.loc("#folder-path")).to_have_value(str(home))
    expect(w.loc(".start-error")).to_have_count(0)
    w.click(".path-row [type=button]")
    expect(w.loc(".browser")).to_have_count(0)


def frame(w):
    w.step("plate")
    w.button("Keyboard")
    expect(w.loc(".keys")).to_contain_text("Move")
    w.click(".dialog-head button")
    w.key("?")
    w.loc(".keys").wait_for()
    w.key("Escape")
    w.p.once("dialog", lambda d: d.accept('Walk Ω: test?'))
    w.write(".session-name")
    expect(w.loc(".session-name")).to_have_text("Walk Ω: test?")
    w.click(".guidance .link >> nth=0")
    w.loc(".app[data-step=gates]").wait_for()
    w.navigate("Plate")
    w.button("Go to the gates", ".guidance")
    w.navigate("Gates")
    for key in ("ArrowDown", "ArrowLeft", "ArrowRight", "ArrowUp", "]", "["):
        w.key(key)
    w.click('.plate-nav .well[aria-label^="A3,"]')
    expect(w.loc(".plate-nav-caption b")).to_have_text("A3")
    w.click(".tab:has-text('To review')")
    w.click(".tab:has-text('Analytes')")
    for target in w.loc(".analyte-row").all():
        w.click(target)
    w.click(w.loc(".analyte-row").first)
    w.click("button.switch")
    w.click(".assist-setup button", timeout=30000)
    w.loc(".assist-settings input.mono").wait_for()
    w.click(".as-head button")
    for button in w.loc(".rail .icon-btn").all():
        w.click(button)
    w.click(".rail-plate")
    w.click('.rail-pop .well[aria-label^="A3,"]')
    w.click(".ah-row button:last-child")


def plate(w, fixture):
    w.navigate("Plate")
    w.click(".inspector .tab >> nth=0")
    for group in (".map-well", ".map-row", ".map-col"):
        for button in w.loc(group).all():
            w.click(button)
    w.click(".map-row >> nth=0")
    w.click(".map-col >> nth=2", modifiers=["Control"])
    w.button("Deselect the wells")
    for name in ("Group", "Dilution", "Type"):
        w.button(name, ".map-foot")
    w.click('.map-well[aria-label^="A3:"]')
    w.click('.map-well[aria-label^="A4:"]', modifiers=["Shift"])
    w.write(".calc button")
    w.history()
    w.click('.map-well[aria-label^="A3:"]')
    w.button("Standard", ".type-seg")
    w.select(".form-grid select", "2")
    for name in ("Empty", "Blank", "Control", "Sample"):
        w.button(name, ".type-seg")
    for field, text in (("sample", "Sérum 42"), ("group", "Control"), ("dilution", "3")):
        w.fill(f'[data-field="{field}"]', text)
    w.select('[data-field=matrix]', "other")
    w.fill("[data-field=matrix] + input", "buffer")
    w.select('[data-field=matrix]', "serum")
    w.fill('.form-grid input[title^="Plates"]', "1")
    w.write(".inspector .actions button.primary")
    w.history("z")
    w.history("Shift+Z", redo=True)
    w.history("Control+z")
    w.history("Control+y", redo=True)
    w.history("Control+z")
    w.history("Control+Shift+Z", redo=True)
    w.history()
    expect(w.loc(".calc-result b")).to_have_text("1:10")
    assert not w.volume_reads, w.volume_reads
    w.fill(".calc input >> nth=0", "20")
    w.fill(".calc input >> nth=1", "60")
    w.select(".calc select", "2")
    expect(w.loc(".calc-result b")).to_have_text("1:16")
    assert w.volume_reads[-1] == ["20", "60"]
    w.write(".calc button")
    expect(w.loc("[data-field=dilution]")).to_have_value("16")
    w.history()
    for opt in w.locator_options("[data-field=preset]"):
        w.select("[data-field=preset]", opt)
        w.click(".preset-controls button")
        w.click(".ghost-bar .quiet")
    w.button("Use names from the files")
    w.click(".ghost-bar .quiet")
    w.download(w.p.get_by_role("button", name="Export the layout"))
    w.upload("Import a layout file", fixture / "layout.csv")
    w.loc(".mapper-table").wait_for()
    for column in w.loc(".mapper-table select").all():
        w.record("map " + column.get_attribute("aria-label"))
        column.select_option(column.input_value())
    w.select(".mapper-table select >> nth=-1", "")
    w.loc(".ghost-bar").wait_for()
    w.click(".mapper button")
    w.upload("Import a layout file", fixture / "layout.csv")
    w.write(".ghost-bar .primary")
    w.click(".inspector .tab >> nth=1")
    w.step("channels")
    for channel in w.loc(".channels select").all():
        w.record("select " + channel.get_attribute("aria-label"))
        original = channel.input_value()
        with w.change():
            channel.select_option("" if original == "Time" else "BL1-A")
        w.history()
        expect(channel).to_have_value(original)
    w.click(".inspector .tab >> nth=2")
    w.step("panel")
    w.download(w.p.get_by_role("button", name="Save the panel as a file"))
    w.click(".fits-list summary")
    w.button("From the library", ".panel-mode")
    w.select(".row-controls select", "0")
    w.click(".row-controls button")
    w.button("One analyte", ".panel-mode")
    w.select("[data-field=id]", "B4")
    w.fill("[data-field=analyte]", "IL-6")
    w.select("[data-field=unit]", "pg/mL")
    w.fill("[data-field=top]", "10000")
    w.fill("[data-field=name]", "Single kit")
    w.select("[data-field=unit]", "ng/mL")
    expect(w.loc("[data-field=top]")).to_have_value("10")
    w.select("[data-field=unit]", "pg/mL")
    w.fill("[data-field=levels]", "8")
    w.fill("[data-field=step]", "4")
    w.button("Build a mix", ".panel-mode")
    for bead in w.loc(".bead-btn").all():
        w.click(bead)
    w.fill(".cell-input.txt-input >> nth=0", "IL-2")
    w.fill(".cell-input.num >> nth=0", "5000")
    w.click(".inspector [type=checkbox] >> nth=0")
    w.fill(".cell-input.mono >> nth=0", "0; 1; 4; 16; 64; 256; 1024; 4096")
    w.click(".inspector [type=checkbox] >> nth=0")
    w.upload("Import a panel file", fixture / "panel.yaml")
    expect(w.loc(".cell-input.txt-input")).to_have_count(13)
    for field in w.loc(".panel-table input").all():
        w.record("fill " + field.get_attribute("aria-label"))
        field.fill(field.input_value())
    w.fill("textarea.paste", "IL-2  9,000 pg/mL\nIL-4  5,000 pg/mL")
    expect(w.loc(".cert-list li")).to_have_count(2)
    w.click(".paste-result .primary")
    expect(w.loc(".cell-input.num").first).to_have_value("9000")
    w.click(".inspector [type=checkbox] >> nth=1")
    w.write(".inspector .actions .primary")
    w.history()
    w.click(".inspector .tab >> nth=0")


def drag(w, selector, points):
    target = w.loc(selector).first
    target.scroll_into_view_if_needed()
    box = target.bounding_box()
    w.record("drag " + selector)
    for i, (x, y) in enumerate(points):
        w.p.mouse.move(box["x"] + box["width"] * x, box["y"] + box["height"] * y, steps=5)
        if not i:
            w.p.mouse.down()
    w.p.mouse.up()


def gates(w):
    w.navigate("Gates")
    w.button("Plate", ".toolbar")
    expect(w.loc(".cell")).to_have_count(96, timeout=40000)
    w.button("Classification")
    w.step("classification")
    w.button("Scatter")
    if w.loc(".film-more").count():
        w.click(".film-more")
        w.click(".left .tab:has-text('Analytes')")
    w.click(".film-item:has-text('F7')")
    w.click(".left .tab:has-text('To review')")
    if w.loc(".rv-notes-head").count():
        w.click(".rv-notes-head")
        w.click(".rv-notes-head")
    w.click(".rv-head:has-text('F7')")
    preview = ".rv.open .actions button:first-child"
    w.click(preview)

    w.click(".preview-bar .quiet", timeout=60000)
    w.click(preview)
    w.loc(".preview-bar").wait_for(timeout=60000)
    w.step("displaced-well")
    w.write(".preview-bar .primary")
    w.history()
    w.history(redo=True)
    w.history()
    if w.loc(".rv-head:has-text('F7')").get_attribute("aria-expanded") != "true":
        w.click(".rv-head:has-text('F7')")
    w.write(".rv.open .actions button:not(.quiet) >> nth=0")
    w.history()
    w.click(".rv-head:has-text('B10')")
    w.click(".rv.open .actions button:last-child")
    w.fill(".keep-row input", "Reviewed the simulated well")
    w.write(".keep-row button")
    if w.loc(".rv.done .rv-head:has-text('B10')").get_attribute("aria-expanded") != "true":
        w.click(".rv.done .rv-head:has-text('B10')")
    w.write(".rv.done .rv-body button")
    w.navigate("Gates")
    w.click(".left .tab:has-text('Analytes')")
    w.button("Plate", ".toolbar")
    w.click(".cell[aria-label^='C4,']", modifiers=["Shift"])
    w.click(".cell[aria-label^='C5,']")
    w.write(".well-wrap button:has-text('selected wells')")
    w.history()
    w.button("Next well", ".toolbar")
    w.button("Previous well", ".toolbar")
    w.button("Pin for comparison")
    w.click(".well-wrap button:has-text('Unpin')")
    w.click(".plate-nav .well[aria-label^='F7,']")
    w.write(".well-wrap button:has-text('Fit the ovals')")
    w.write(".well-wrap button:has-text('Use the plate ovals')")
    w.button("All wells overlaid")
    w.click(".well-wrap button:has-text('Place all ovals')")
    w.click(".dialog-foot .quiet", timeout=90000)
    w.click(".well-wrap button:has-text('Place all ovals')")
    w.loc(".dialog-foot .primary").wait_for(timeout=90000)
    w.write(".dialog-foot .primary")
    w.history()
    w.button("This well")
    w.step("gates")
    for handle in (".handle-hit.rot", ".handle-hit:not(.rot)", ".oval-body"):
        with w.change():
            drag(w, handle, [(.5, .5), (.8, .6)])
        w.history()
    drag(w, 'rect[style*="row-resize"]', [(.3, .25), (.3, .7)])
    w.loc(".brush-rect").first.wait_for()
    w.key("Escape")
    drag(w, 'rect[style*="crosshair"]', [(.1, .1), (.3, .1), (.3, .25), (.1, .2), (.1, .1)])
    w.loc(".lasso").first.wait_for()
    w.key("Escape")
    for selector, key in ((".oval-focus", "ArrowRight"), (".band-hit", "ArrowUp")):
        w.loc(selector).first.focus()
        with w.change():
            w.key(key)
        w.history()
    w.click(".toolbar button[title^='Mark']")
    w.key("Space")
    w.key("Escape")
    w.loc(".cell").first.wait_for()
    w.key("Enter")
    w.loc(".well-wrap").wait_for()
    w.button("Plate", ".toolbar")
    w.loc("input[type=range]").focus()
    with w.change():
        w.key("ArrowRight")
    w.history()
    w.button("Well", ".toolbar")
    w.button("Plate", ".toolbar")


def signals(w):
    w.navigate("Signals")
    w.click(".analyte-row >> nth=0")
    w.click(".guide-btn")
    for cell in w.loc(".heat-cell").all():
        w.click(cell)
    w.click(".heat-cell[aria-label^='G4:']")
    w.step("signals")
    for title in ("Beads", "CV", "Change", "Signal"):
        w.button(title, ".step-area")
        expect(w.loc(".heat-cell")).to_have_count(96)
    for idx in (1, 2, 3, 0):
        w.write(w.loc(".pop-choice .seg button").nth(idx))
    w.click(".pop-choice > button")
    w.write(".dialog-foot .primary")
    w.click(".ridge-label rect:has(title) >> nth=0")
    w.click('.ridge-label rect[style*="pointer"]:not(:has(title)) >> nth=0')
    w.click(".ridge-label rect:has(title) >> nth=0")
    w.click(".order-dot >> nth=2")
    w.click(".heat-cell[aria-label^='A3:']")
    expect(w.loc(".rep-seg button")).to_have_count(2)
    for rep in w.loc(".rep-seg button").all():
        w.click(rep)
    w.click(".chain-head .icon-btn")
    expect(w.loc(".chain")).to_have_class(re.compile("closed"))
    w.click(".chain-head .icon-btn")
    for i in range(5):
        w.click(w.loc(".link-cell").nth(i))
        w.navigate("Signals")


def curves(w):
    w.navigate("Curves")
    w.button("All analytes", ".toolbar")
    expect(w.loc(".step-area .mini")).to_have_count(13)
    w.step("curves")
    for i in range(13):
        w.click(w.loc(".step-area .mini").nth(i))
        w.loc(".model-seg").wait_for()
        w.key("Escape")
    w.button("One analyte", ".toolbar")
    w.button("Next analyte")
    w.button("Previous analyte")
    w.button("All analytes", ".toolbar")
    w.button("Compare with and without D2")
    w.click(".pending-card button")
    w.step("comparison")
    w.click(".side tbody tr:has-text('D1')")
    w.loc(".step-area .std-hit[aria-label^='Well C2,']").focus()
    w.key("Enter")
    expect(w.loc(".card:not(.pending-card) h3")).to_contain_text("C2")
    w.click(".step-area .std-hit[aria-label^='Well D2,']")
    card = ".side .card:not(.pending-card) .actions"
    w.click(card + " button")
    w.click(".reasons button.quiet")
    w.click(card + " button")
    for radio in w.loc(".reasons [type=radio]").all():
        w.click(radio)
    w.fill(".reasons [type=text]", "Simulated outlier")
    w.write(".reasons .primary")
    if w.loc(".effects-bar button").count() == 3:
        w.click(".effects-bar button >> nth=0")
        w.click(".dialog-head button")
        w.click(".effects-bar .icon-btn")
    w.write(card + " button:first-child")
    if w.loc(".effects-bar button").count():
        with w.change("undo"):
            w.button("Undo", ".effects-bar")
        w.history(redo=True)
    w.click(card + " button")
    w.click(".reasons [type=radio] >> nth=0")
    w.click(".reasons .actions button >> nth=1")
    w.write(".dialog-foot .primary")
    w.click(card + " button.quiet")
    w.write(".dialog-foot .primary")
    for name in ("4PL", "5PL", "Automatic"):
        w.button(name, ".model-seg")
        if name == "4PL":
            w.click(".model-seg + .actions button:last-child")
            w.click(".dialog-foot .quiet", timeout=90000)
            w.click(".model-seg + .actions button:last-child")
            w.loc(".dialog-foot .primary").wait_for(timeout=90000)
            w.write(".dialog-foot .primary")
            w.history()
            w.button(name, ".model-seg")
        w.write(".model-seg + .actions .primary")
    w.click(".advanced summary")
    for value in ("1/y", "1/y2", "none", "relative"):
        with w.change():
            w.select(".advanced select", value)


def results(w):
    w.navigate("Results")
    w.step("results")
    w.click("th.an >> nth=1")
    w.click("td.val >> nth=1")
    w.button("Wells", ".toolbar")
    if w.loc("td.withheld-cell").count():
        w.click(w.loc("td.withheld-cell").first)
        w.click(".withheld-banner button")
        w.loc(".app[data-step=gates]").wait_for()
        w.navigate("Results")
    for title in ("In the well", "Replicate means", "Adjusted for dilution"):
        w.button(title, ".toolbar")
    for unit in ("ng/mL", "µg/mL", "pg/mL"):
        w.select(".toolbar select", unit)
        expect(w.loc(".toolbar select")).to_have_value(unit)
    w.button("Plots", ".toolbar")
    w.step("plots")
    for i in range(13):
        w.click(w.loc(".plots-grid-wrap .mini").nth(i))
        w.click(".plots-big .panel-head button")
    for key in ("Enter", "Space"):
        w.loc(".plots-grid-wrap .mini").first.focus()
        w.key(key)
        w.click(".plots-big .panel-head button")
    w.button("Table", ".toolbar")
    for key, page in enumerate(("plate", "gates", "signals", "curves", "results"), 1):
        w.key(str(key))
        w.loc(f'.app[data-step={page}]').wait_for()


def exports(w):
    w.button("Export", ".topbar")
    w.click(".export-open .link")
    w.button("Export", ".topbar")
    w.fill(".operator-row input", "Walk Ω")
    w.write(".operator-row button")
    buttons = w.loc(".export-list button")
    expect(buttons).to_have_count(18)
    w.step("export")
    for target in buttons.all():
        w.download(target)
        print(w.saved[-1], flush=True)
    w.click(".dialog-head button")


def demonstration(w, fixture):
    w.open()
    frame(w)
    plate(w, fixture)
    gates(w)
    signals(w)
    curves(w)
    results(w)
    exports(w)
    # The guidance links depend on which review items are still open.
    for step in ("Plate", "Gates", "Signals", "Curves", "Results"):
        w.navigate(step)
        for selector in (".well-link", ".link", ".guide-btn"):
            target = w.loc(".guidance " + selector).first
            if target.is_visible():
                if selector == ".guide-btn" and not target.inner_text().startswith(("Go to", "Open ")):
                    continue
                w.click(target)
                w.navigate(step)
    w.check()


def session(w):
    w.loc(".app").wait_for(timeout=240000)
    expect(w.loc(".app")).to_have_attribute("data-step", "plate")
    return parse_qs(urlsplit(w.p.url).query)["session"][0]


def back(w):
    # The previous document's load state can already be idle during a new plate computation.
    w.p.wait_for_function("""async () => {
        const a = (await import('/js/store.js')).analysis.value;
        return a && !a.intervals_pending;
    }""", timeout=180000)
    w.click("a.brand-name")
    expect(w.loc("#folder-path")).not_to_have_value("", timeout=30000)


def drop_and_reopen(w, plate, env):
    # Use a browser FileList with actual FCS bytes in the native drag data store.
    files = sorted(plate.glob("*.fcs"))[:8]
    assert len(files) == 8
    w.p.evaluate("""() => {
        const input = document.createElement("input");
        input.type = "file"; input.multiple = true; input.id = "drop-files";
        document.body.append(input);
    }""")
    w.loc("#drop-files").set_input_files(files)
    transfer = w.loc("#drop-files").evaluate_handle("""input => {
        const dt = new DataTransfer();
        for(const f of input.files) dt.items.add(f);
        input.remove(); return dt;
    }""")
    for event in ("dragover", "drop"):
        w.record(event)
        w.loc(".start-open").dispatch_event(event, {"dataTransfer": transfer})
    transfer.dispose()
    dropped = session(w)
    store = Path(env["LEGENDPLEX_ANALYZER_SESSIONS"])
    assert len(list((store / dropped / "raw").glob("*.fcs"))) == len(files)
    w.step("dropped")
    back(w)
    recent = w.loc(".recent-row").filter(has_text="dropped files")
    w.click(recent)
    assert session(w) == dropped
    w.step("recent-reopened")
    back(w)
    w.p.once("dialog", lambda d: d.accept())
    w.click(".recent li:has(.recent-row:has-text('dropped files')) .quiet")
    expect(recent).to_have_count(0)
    assert not (store / dropped).exists()
    assert all(f.is_file() for f in files)
    for path in store.rglob("*"):
        valid_filename(path.name)
    return dropped
