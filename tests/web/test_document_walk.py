"""Click through a document proposal on a running application and an invented plate."""

from test_interface_walk import walk  # noqa: F401


def test_design_files(walk, demo_folder, tmp_path):
    from assistant_ui import mock_provider, answered
    from playwright.sync_api import expect
    from reportlab.pdfgen.canvas import Canvas

    w, _, env = walk
    w.open(demo_folder[0])
    doc = tmp_path / "Design notes.pdf"
    pdf = Canvas(str(doc), invariant=1)
    pdf.drawString(50, 740, "A3 diluted 1:12.")
    pdf.save()
    response = {"fill": [dict(form="wells", wells=["A3"], values=[dict(field="dilution", value="12")],
                              preset="", beads=[], why="D1P1")]}
    with mock_provider(env, replies=[response]) as (requests, _):
        w.click("button.switch")
        with w.p.expect_file_chooser() as choice:
            w.button("Attach files")
        choice.value.set_files(doc)
        w.click(".doc-open")
        expect(w.loc(".doc-reading pre")).to_contain_text("A3 diluted 1:12.")
        expect(w.loc(".doc-reading img")).to_be_visible()
        w.step("reading")
        w.button("Close", ".doc-reading")
        payload = w.p.evaluate_handle("""() => {
          const dt = new DataTransfer();
          dt.items.add(new File(['Well,Sample,Dilution\\nB4,Amber,8'], 'Map.csv', {type:'text/csv'}));
          return dt;
        }""")
        w.loc("aside.assistant").dispatch_event("drop", {"dataTransfer": payload})
        expect(w.loc(".doc-open")).to_have_count(2)
        w.click(w.loc(".doc-open").last)
        expect(w.loc(".doc-table")).to_contain_text("Amber")
        w.button("Close", ".doc-reading")
        w.button("Propose set-up")
        preview = w.loc(".send-preview")
        expect(preview).to_be_visible(timeout=30000)
        expect(preview.locator(".request-images img")).to_have_count(1)
        body = preview.locator(".request-body").text_content()
        assert not requests and "D1P1" in body and "1:12" in body
        assert all(x not in body for x in ("Design notes.pdf", "Map.csv", "Amber", str(tmp_path)))
        w.button("Design pages")
        w.step("private-preview")
        w.button("Send this")
        answered(w, 0)
        assert requests == [body]
        bar = w.loc(".fill-bar")
        expect(bar).to_contain_text("Design notes.pdf, page 1")
        expect(bar).to_contain_text("Map.csv, sheet 1")
        expect(bar).to_contain_text("Please check")
        for size, width, height in (("large", 2300, 1440), ("small", 1280, 800)):
            w.p.set_viewport_size({"width": width, "height": height})
            for look in ("light", "dark"):
                switch = w.loc(f'.topbar [aria-label*="{look} look"]')
                if switch.count():
                    w.click(switch)
                assert w.p.evaluate("document.documentElement.scrollWidth <= innerWidth")
                w.step(f"documents-{size}-{look}")
        w.button("Change", ".fill-bar")
        w.button("Accept all", ".fill-bar")
        w.loc(".fill-bar").get_by_role("button", name="Undo", exact=True).wait_for(timeout=60000)
        state = """async () => {
            const st = await import('/js/store.js');
            const api = await import('/js/api.js');
            return (await api.getJSON('/sessions/' + st.sessionId.value + '/state')).session.wells;
        }"""
        assert w.p.evaluate(state)["A3"]["dilution"] == 12
        w.button("Undo", ".fill-bar")
        w.p.wait_for_function("async () => (await (" + state + ")()).A3.dilution !== 12", timeout=90000, polling=300)
        w.button("Remove Design notes.pdf")
        expect(w.loc(".doc-open")).to_have_count(1)
        w.p.reload()
        w.loc(".app[data-step]").wait_for(timeout=60000)
        if not w.loc(".assistant").count():
            w.click("button.switch")
        expect(w.loc(".doc-open")).to_have_count(1)
        expect(w.loc(".doc-open")).to_contain_text("Map.csv")
        w.button("Propose set-up")
        expect(w.loc(".fill-bar")).to_contain_text("Amber")
        assert len(requests) == 1
        w.button("Dismiss all", ".fill-bar")
        w.button("Remove Map.csv")
        expect(w.loc(".doc-open")).to_have_count(0)
        w.check()


def test_local_table_with_the_model_switched_off(walk, demo_folder, tmp_path):
    from playwright.sync_api import expect

    w, _, _ = walk
    w.open(demo_folder[0])
    w.click("button.switch")
    table = tmp_path / "Dilutions.csv"
    table.write_text("Well,Dilution\nA3,neat\nA4,12\n", encoding="utf-8")
    with w.p.expect_file_chooser() as choice:
        w.button("Attach files")
    choice.value.set_files(table)
    w.button("Propose set-up")
    expect(w.loc(".fill-bar")).to_contain_text("Dilutions.csv, sheet 1", timeout=30000)
    expect(w.loc(".exchange .meta-line")).to_contain_text("without a model")
    expect(w.loc(".send-preview")).to_have_count(0)
    w.p.set_viewport_size({"width": 2300, "height": 1440})
    cell = w.loc(".map-well[aria-label^='A3:'] .wbot")
    expect(cell).to_be_visible()
    assert cell.evaluate("el => el.getBoundingClientRect().right <= el.closest('button').getBoundingClientRect().right")
    w.button("Dismiss all", ".fill-bar")
    w.check()


def test_accept_only_agreed_cells_then_enter_a_dilution(walk, tmp_path):
    """Check exclusions on the page, the actual committed fields and a manual edit."""
    from assistant_ui import mock_provider, answered
    from playwright.sync_api import expect
    from reportlab.pdfgen.canvas import Canvas
    from legendplex_analyzer.engine import simulate

    w, _, env = walk
    raw = tmp_path / "Simulated"
    simulate.make_plate(simulate.SINGLE_DESIGN, folder=raw)
    for extra in ("panel.yaml", "layout.csv"):
        (raw / extra).unlink()
    grid, kit = tmp_path / "Plate.pdf", tmp_path / "Kit.pdf"
    pdf = Canvas(str(grid), invariant=1, pagesize=(850, 520))
    pdf.drawString(30, 460, "Standards S0 (blank) to S7 (top) in columns 11 and 12.")
    pdf.setFont("Helvetica", 8)
    expected = {}
    for col in range(12):
        x = 54 + 62*col
        pdf.drawString(x+20, 415, str(col+1))
        for i, r in enumerate("ABCDEFGH"):
            y = 380-32*i
            well = r+str(col+1)
            if not col:
                pdf.drawString(30, y, r)
            pdf.rect(x, y-8, 62, 32)
            if col >= 10:
                label = f"S{7-i}"
                expected[well] = dict(type="standard", level=7-i)
            elif i < 4 and col < 9:
                name = f"Sample {3*i+col//3+1}"
                label = name+" 1:10"
                expected[well] = dict(type="sample", name=name, dilution=10)
            else:
                continue
            pdf.drawString(x+2, y, label)
    pdf.save()
    pdf = Canvas(str(kit), invariant=1)
    for i, row in enumerate([["Bead", "Target", "Top (pg/mL)"], ["A5", "IL-6", "250"],
                             ["A6", "IL-8", "500"], ["B4", "IL-10", "750"]]):
        for j, value in enumerate(row):
            pdf.drawString(45+125*j, 690-i*30, value)
    pdf.drawString(45, 520, "Correction for this lot: IL-6 is on bead A6 and IL-8 is on bead A5.")
    pdf.save()
    expected["D1"].pop("dilution")
    wrong = dict(form="wells", wells=["D1"], values=[dict(field="dilution", value="25")],
                 preset="", beads=[], why="D1P1")
    state = """async () => {
        const st = await import('/js/store.js');
        const api = await import('/js/api.js');
        const s = (await api.getJSON('/sessions/' + st.sessionId.value + '/state')).session;
        return {wells:s.wells, panel:s.panel};
    }"""
    with mock_provider(env, replies=[{"fill": [wrong]}]):
        w.p.set_viewport_size(dict(width=2300, height=1440))
        w.open(raw)
        before = w.p.evaluate(state)
        w.click("button.switch")
        with w.p.expect_file_chooser() as chooser:
            w.button("Attach files")
        chooser.value.set_files([grid, kit])
        expect(w.loc(".doc-open")).to_have_count(2)
        w.button("Propose set-up")
        w.loc(".send-preview").wait_for(timeout=60000)
        w.button("Send this")
        answered(w, 0)
        expect(w.loc(".doc-open-fields")).to_contain_text("Not filled")
        questions = w.loc(".question")
        expect(questions).to_have_count(2)
        for term in ("IL-6", "IL-8", "A5", "A6", "Kit.pdf", "table", "statement"):
            expect(questions.filter(has_text="pairings")).to_contain_text(term)
        change = questions.filter(has_text="D1")
        for term in ("25", "10", "model", "Plate.pdf"):
            expect(change).to_contain_text(term)
        entries = w.p.evaluate("async () => (await import('/js/forms.js')).bundle.value.entries")
        edits = [ed for e in entries for ed in e["edits"]]
        offered = {k: row for ed in edits for k, row in ed.get("wells", {}).items()}
        assert offered == expected
        panel, = [ed["panel"] for ed in edits if ed["type"] == "set_panel"]
        assert panel["beads"] == [dict(id="B4", size="B", analyte="IL-10", top=750)]
        assert panel["standards"] == dict(levels=None, step=None)
        assert w.p.evaluate(state) == before
        bar = w.loc(".fill-bar")
        if bar.locator("button[aria-expanded=false]").count():
            w.click(bar.locator("button[aria-expanded=false]").first)
        for size, width, height in (("large", 2300, 1440), ("small", 1280, 800)):
            w.p.set_viewport_size(dict(width=width, height=height))
            for look in ("light", "dark"):
                switch = w.loc(f'.topbar [aria-label*="{look} look"]')
                if switch.count():
                    w.click(switch)
                w.loc(".doc-open-fields").evaluate('el=>el.scrollIntoView({block:"start"})')
                w.p.wait_for_timeout(220)
                assert w.p.evaluate("document.documentElement.scrollWidth <= innerWidth")
                assert questions.evaluate_all("qs=>qs.every(x=>x.scrollWidth<=x.clientWidth+1)")
                w.step(f"agreement-{size}-{look}")
        w.p.set_viewport_size(dict(width=2300, height=1440))
        w.button("Accept all", ".fill-bar")
        bar.get_by_role("button", name="Undo", exact=True).wait_for(timeout=120000)
        saved = w.p.evaluate(state)
        assert saved["panel"]["beads"] == panel["beads"] and saved["panel"]["standards"] == panel["standards"]
        assert not saved["panel"].get("pending") and not saved["panel"]["top_confirmed"]
        assert set(saved["wells"]) == set(expected)
        for k, row in expected.items():
            assert {f: saved["wells"][k][f] for f in row} == row
        assert saved["wells"]["D1"]["dilution"] is None
        w.click(change.locator(".q-text"))
        field = '.insp-body input[data-field="dilution"]'
        expect(w.loc('.insp-body input[data-field="sample"]')).to_have_value("Sample 10")
        expect(w.loc(field)).to_have_value("")
        w.fill(field, "10")
        w.button("Apply to this well")
        w.p.wait_for_function("async () => (await ("+state+")()).wells.D1.dilution===10", timeout=90000, polling=400)
        w.step("manual-dilution")
        # Rejoining its triplicate renumbers the two following replicates.
        saved["wells"]["D1"]["dilution"] = 10
        for n in (1, 2, 3):
            saved["wells"]["D"+str(n)]["replicate"] = n
        assert w.p.evaluate(state) == saved
        w.check()


def test_rejected_attachments(walk, demo_folder, tmp_path):
    from design_files import make_files
    from design_walk import invalid

    w, _, _ = walk
    make_files(tmp_path)
    w.open(demo_folder[0])
    invalid(w, tmp_path)


def _plate_and_files(w, tmp_path):
    import json
    from design_files import extract_all, make_files
    from legendplex_analyzer.engine import simulate

    folder = tmp_path / "Plate 01"
    simulate.make_plate(simulate.SINGLE_DESIGN, folder=folder)
    for name in ("panel.yaml", "layout.csv"):
        (folder / name).unlink()
    make_files(tmp_path)
    (tmp_path / "linux.json").write_text(json.dumps(extract_all(tmp_path)), encoding="utf-8")
    w.open(folder)


def test_replacement_and_local_tables(walk, tmp_path):
    from design_walk import tables

    w, _, _ = walk
    _plate_and_files(w, tmp_path)
    tables(w, tmp_path)


def test_mixed_design_review_and_keep(walk, tmp_path):
    from design_walk import outside

    w, _, env = walk
    _plate_and_files(w, tmp_path)
    outside(w, env, tmp_path)
