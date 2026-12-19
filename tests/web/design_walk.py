"""Shared Chromium and packaged Edge checks. Only drive the public interface."""
from playwright.sync_api import expect
from design_files import GOOD, BAD, KIT, SLIDE, NOTES, SHEET, TABLE, PNG, JPEG
from assistant_ui import accept, answered, mock_provider


def attach(w, files, *, drop=False):
    if drop:
        # Give the browser real disk-backed files, then deliver them via its drag target.
        w.record("drop " + ", ".join(f.name for f in files))
        picker = w.p.evaluate_handle("""() => {
            const input = document.createElement('input');
            input.type = 'file'; input.multiple = true; return input;
        }""")
        picker.as_element().set_input_files(files)
        dt = picker.evaluate_handle("""e => {
            const dt = new DataTransfer();
            for (const f of e.files) dt.items.add(f);
            return dt;
        }""")
        for event in ("dragover", "drop"):
            w.loc("aside.assistant").dispatch_event(event, {"dataTransfer": dt})
        dt.dispose()
        picker.dispose()
    else:
        with w.p.expect_file_chooser() as chooser:
            w.button("Attach files")
        chooser.value.set_files(files)


def invalid(w, folder):
    w.click("button.switch")
    messages = {}
    for i, (name, reason) in enumerate(BAD.items()):
        attach(w, [folder / name], drop=i % 2 == 1)
        alert = w.loc(".doc-tray [role=alert]")
        expect(alert).to_contain_text(reason, timeout=30000)
        messages[name] = alert.inner_text()
        expect(w.loc(".doc-open")).to_have_count(0)
        w.step("refusal-" + str(i))
    return messages


def inspect_files(w, folder):
    import json

    reference = json.loads((folder / "linux.json").read_text(encoding="utf-8"))
    attach(w, [folder / n for n in GOOD[:3]])
    expect(w.loc(".doc-open")).to_have_count(3, timeout=60000)
    attach(w, [folder / n for n in GOOD[3:]], drop=True)
    expect(w.loc(".doc-open")).to_have_count(7, timeout=60000)
    for name in GOOD:
        w.click(w.loc(".doc-open").filter(has_text=name))
        viewer = w.loc(".doc-reading")
        expect(viewer.locator("h2")).to_have_text(name)
        pages = reference[name]["pages"]
        expect(viewer.locator("section")).to_have_count(len(pages))
        for i, page in enumerate(pages):
            shown = viewer.locator("section").nth(i)
            assert shown.locator("pre").all_text_contents() == ([page["text"]] if page["text"].strip() else [])
            assert shown.locator("table").evaluate_all("""ts => ts.map(t =>
                Array.from(t.rows, r => Array.from(r.cells, c => c.textContent)))""") == page["tables"]
            pixels = shown.locator("img").evaluate_all("""async imgs => Promise.all(imgs.map(async i => {
                await i.decode();
                const c = document.createElement('canvas');
                c.width = i.naturalWidth; c.height = i.naturalHeight;
                const ctx = c.getContext('2d'); ctx.drawImage(i, 0, 0);
                const rgba = ctx.getImageData(0, 0, c.width, c.height).data;
                const rgb = rgba.filter((_, n) => n % 4 !== 3);
                const hash = await crypto.subtle.digest('SHA-256', rgb);
                return ['RGB', c.width, c.height,
                    Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('')];
            }))""")
            assert pixels == page["images"], (name, pixels, page["images"])
        w.step("viewer-" + reference[name]["kind"])
        w.button("Close", ".doc-reading")


def choose(w, names):
    for name in GOOD:
        box = w.loc(".doc-row").filter(has_text=name).locator("input")
        if box.count() and box.is_checked() != (name in names):
            w.click(box)


def expanded(w):
    bar = w.loc(".fill-bar")
    expect(bar).to_contain_text("Please check", timeout=30000)
    collapsed = bar.locator("button[aria-expanded=false]")
    if collapsed.count():
        w.click(collapsed)
    return bar


def saved(w):
    return w.p.evaluate("""async () => {
        const st = await import('/js/store.js');
        const api = await import('/js/api.js');
        const state = await api.getJSON('/sessions/' + st.sessionId.value + '/state');
        return state.session;
    }""")


def undo(w, before):
    with w.change("undo"):
        w.button("Undo", ".fill-bar", timeout=60000)
    after = saved(w)
    for key in ("wells", "panel", "channels", "name", "meta"):
        assert after.get(key) == before.get(key), key


# Independent answer keys. One field is one editable attribute of one well or bead.
TABLES = {"D6": {"dilution": 16}, "D7": {"dilution": 20},
          "E7": {"type": "sample", "name": "Indigo", "dilution": 8},
          "E8": {"type": "sample", "name": "Ochre", "dilution": 4}}
DESIGN = {**TABLES, "A3": {"dilution": 12},
          "B4": {"type": "sample", "name": "Amber", "dilution": 8},
          "C5": {"type": "sample", "name": "Coral", "dilution": 6},
          "F5": {"dilution": 15}, "G6": {"dilution": 25}}


def check_saved(w, before, key):
    after = saved(w)
    assert not before["wells"] and not (before.get("panel") or {}).get("beads")
    for field in ("channels", "meta", "name", "source"):
        assert after.get(field) == before.get(field), field
    blank = dict(type="empty", level=None, name="", group="", matrix="", dilution=None,
                 set="1", expected=None, expected_unit=None, tolerance=None, note="")
    expected = {well + "." + k: v for well, row in key.items() for k, v in row.items()}
    actual = {well + "." + k: v for well, row in after["wells"].items()
              for k, v in row.items() if k != "replicate" and v != blank[k]}
    if key is DESIGN:
        expected.update(code="B4", analyte="IL-6", top=750, unit="pg/mL")
        panel = after["panel"]
        assert not panel.get("name") and not panel.get("top_confirmed") and not panel.get("pending")
        assert panel["standards"] == {"levels": None, "step": None}
        bead, = panel["beads"]
        assert bead["size"] == "B" and not bead.get("concentrations")
        actual.update(code=bead["id"], analyte=bead["analyte"], top=bead["top"], unit=panel["unit"])
        assert not ({"F5", "G6"} & set(after["wells"])), "Picture-only claims must stay open"
    else:
        assert after.get("panel") == before.get("panel")
    wrong = {k: v for k, v in actual.items() if expected.get(k) != v}
    assert not wrong, wrong
    return {"saved": actual, "wrong": wrong, "open": sorted(expected.keys() - actual.keys()), "total": len(expected)}


def tables(w, folder):
    before = saved(w)
    w.p.set_viewport_size({"width": 1440, "height": 900})
    light = w.loc('.topbar [aria-label*="light look"]')
    if light.count():
        w.click(light)
    w.click("button.switch")
    attach(w, [folder / TABLE])
    expect(w.loc(".doc-open")).to_have_count(1)
    w.button("Propose set-up")
    expect(answered(w, 0)).to_contain_text("without a model")
    expect(expanded(w)).to_contain_text(TABLE + ", sheet 1")
    expect(w.loc(".assist-head .loc-badge")).to_have_text("No model connected")
    w.step("guide-design")
    w.button("Change", ".fill-bar")
    dilution = '.insp-body input[data-field="dilution"]'
    expect(w.loc(dilution)).to_have_value("8")
    w.fill(dilution, "11")
    expect(w.loc(".fill-bar")).to_contain_text("1:11")
    expect(w.loc(".fill-bar")).to_contain_text("in the form")
    assert saved(w)["wells"] == before["wells"]
    attach(w, [folder / SHEET], drop=True)
    expect(w.loc(".doc-open")).to_have_count(2)
    choose(w, [SHEET])
    w.button("Propose set-up")
    expect(answered(w, 1)).to_contain_text("without a model")
    bar = expanded(w)
    expect(bar).to_contain_text(SHEET + ", sheet 1")
    expect(bar).not_to_contain_text(TABLE)
    expect(bar).not_to_contain_text("Indigo")
    expect(bar).not_to_contain_text("1:11")
    w.step("replacement")
    w.button("Dismiss all", ".fill-bar")
    expect(bar).to_have_count(0)
    assert saved(w)["wells"] == before["wells"]
    choose(w, [SHEET, TABLE])
    w.button("Propose set-up")
    expect(answered(w, 2)).to_contain_text("without a model")
    expect(w.loc(".send-preview")).to_have_count(0)
    bar = expanded(w)
    for name in (TABLE, SHEET):
        expect(bar).to_contain_text(name + ", sheet 1")
    w.step("table-proposal")
    accept(w)
    score = check_saved(w, before, TABLES)
    assert not score["open"]
    undo(w, before)
    return score


def mixed(w, folder, requests=None):
    before = saved(w)
    inspect_files(w, folder)
    w.fill("textarea.ask-field", "A3 diluted 1:12.")
    w.button("Propose set-up")
    if requests is not None:
        preview = w.loc(".send-preview")
        expect(preview).to_be_visible(timeout=30000)
        body = preview.locator(".request-body").text_content()
        assert not requests and all(t in body for t in ("D1P1", "D1P2", "1:4", "1:12"))
        assert not any(t in body for t in (*GOOD, str(folder), "Indigo", "Ochre", "D4P1", "D5P1"))
        w.button("Design pages")
        w.step("preview-pages")
        w.button("Images", ".send-preview")
        images = preview.locator(".request-images img")
        expect(images).to_have_count(4)
        for image in images.all():
            image.scroll_into_view_if_needed()
            assert image.evaluate("async i => {await i.decode(); return i.src}") in body
        w.step("preview-images")
        assert requests == []
        w.button("Send this")
    exchange = answered(w, 0)
    if requests is not None:
        assert requests == [body]
        expect(exchange.locator(".doc-open-fields")).to_contain_text("Not filled")
        conflict = exchange.locator(".question").filter(has_text="B4")
        for text in ("disagree", "19", "8", SLIDE, "model"):
            expect(conflict).to_contain_text(text)
        expect(exchange.locator(".question").filter(has_text="G6")).to_contain_text("picture")
    else:
        expect(w.loc(".send-preview")).to_have_count(0)
        w.click(exchange.get_by_role("button", name="What was sent"))
        expect(exchange.locator(".sent img")).to_have_count(4)
        w.step("local-request")
        w.click(exchange.get_by_role("button", name="Hide what was sent"))
    expect(exchange).to_contain_text("I used your words")
    expect(exchange).to_contain_text(KIT + ", page 2")
    bar = expanded(w)
    for text in (KIT + ", page 1", SLIDE + ", slide 1", NOTES + ", page 1", TABLE + ", sheet 1",
                 SHEET + ", sheet 1", "1:12", "750"):
        expect(bar).to_contain_text(text)
    assert saved(w)["wells"] == before["wells"]
    w.step("check-sources")
    w.button("Change", ".fill-bar")
    w.step("panel-change")
    accept(w)
    score = check_saved(w, before, DESIGN)
    assert score["saved"]["A3.dilution"] == 12
    if requests is not None:
        assert score["open"] == ["B4.dilution", "F5.dilution", "G6.dilution"], score
    w.step("committed")
    undo(w, before)
    return score


def _claim(well, value, why):
    return dict(form="wells", wells=[well], values=[dict(field="dilution", value=str(value))],
                preset="", beads=[], why=why)


def outside(w, env, folder):
    # One false printed value, one image-only claim, then an older typed value
    # competing with a new document reading. Only the operator may retain it.
    replies = [{"fill": [_claim("B4", 19, "D2P1"), _claim("G6", 25, "D7P1 picture 1 | G6 diluted 1:25.")]},
               {"fill": [_claim("D6", 32, "")]}]
    with mock_provider(env, replies=replies) as (requests, _):
        w.click("button.switch")
        score = mixed(w, folder, requests)
        w.fill("textarea.ask-field", "D6 diluted 1:32.")
        w.button("Ask")
        w.loc(".send-preview").wait_for(timeout=30000)
        reviewed = w.loc(".request-body").text_content()
        assert len(requests) == 1
        w.button("Send this")
        answered(w, 1)
        assert len(requests) == 2 and requests[-1] == reviewed
        expect(w.loc(".fill-bar")).to_contain_text("1:32")
        choose(w, [SHEET])
        w.button("Propose set-up")
        expect(answered(w, 2)).to_contain_text("I used your words")
        expect(w.loc(".fb-earlier")).to_contain_text("D6")
        expect(w.loc(".fb-current")).to_contain_text("D7")
        accept(w)
        first = saved(w)
        assert first["wells"]["D7"]["dilution"] == 20 and "D6" not in first["wells"]
        w.step("earlier-waits")
        accept(w, "Keep", ".fb-value")
        wells = saved(w)["wells"]
        assert wells["D6"]["dilution"] == 32 and wells["D7"]["dilution"] == 20
        undo(w, first)
        assert len(requests) == 2
        w.check()
        return score
