"""Render the actual page modules with deterministic session and Assistant responses."""
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

WEB = Path(__file__).resolve().parents[2] / "legendplex_analyzer" / "web"


@pytest.fixture(scope="module")
def browser():
    pw = pytest.importorskip("playwright.sync_api")
    with pw.sync_playwright() as playwright:
        root = Path(os.getenv("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright"))
        chrome = max(root.glob("chromium-*/chrome-linux64/chrome"), default=None)
        if not chrome:
            chrome = next(root.glob("chromium_headless_shell-*/**/chrome-headless-shell"), None)
        if not chrome and not Path(playwright.chromium.executable_path).is_file():
            pytest.skip("Chromium is not installed")
        b = playwright.chromium.launch(executable_path=str(chrome) if chrome else None, headless=True, args=["--no-sandbox"])
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def page(browser):
    page = browser.new_page()
    page.set_default_timeout(6000)
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def serve(route):
        path = urlsplit(route.request.url).path
        if path == "/":
            route.fulfill(content_type="text/html", body='<div id="app"></div><div id="bar"></div>')
        elif path.startswith("/fonts/") and path.endswith(".woff2"):
            route.fulfill(path=WEB / path[1:], content_type="font/woff2")
        elif path.startswith(("/js/", "/vendor/")):
            route.fulfill(path=WEB / path[1:], content_type="text/javascript")
        else:
            route.abort()

    page.route("**/*", serve)
    page.goto("http://localhost/")
    page.evaluate("""async () => {
        window.st = await import('/js/store.js');
        window.forms = await import('/js/forms.js');
        window.assist = await import('/js/views/assistant.js');
        const {h,render} = await import('/js/lib.js');
        window.mount = (component, id="app") => render(h(component), document.getElementById(id));
        const well = {type:'sample', name:'D1', group:'LPS', dilution:2, set:'RunB', matrix:'serum'};
        window.plate = {rev:3, sets:['RunB'], wells:[{...well,well:'A3'},{...well,well:'A4',matrix:'plasma'},
          {...well,well:'A5'}], beads:[{id:'A5',size:'A',analyte:'IL-4',unit:'pg/mL',rank:0,of:1}],
          curves:{'A5@RunB':{model:'4PL',grid:{x:[1,100],y:[20,500]},limits:{lloq:1,uloq:100},
            points:[{level:1,nominal:5,back:4.9,signal:50,well:'B1'}]}},
          concentrations:{columns:['well','bead','in_well','adjusted','status'],rows:[
            ['A3','A5',3.53,7.06,'quantifiable'],['A4','A5',4,8,'quantifiable']]}};
        window.channel = 'PE';
        window.json = (obj) => new Response(JSON.stringify(obj), {headers:{'Content-Type':'application/json'}});
        window.mock = (url) => {
          if(url.endsWith('/state'))return json({rev:3,session:{channels:{reporter:channel},wells:{}}});
          if(url.endsWith('/analysis'))return json(plate);
          if(url.endsWith('/assistant/config'))return json({settings:{enabled:true,provider:'local'},
            providers:[{provider:'local',ready:true}],last_check:{summary:{
              images:{found:7,defects:9},facts:{failed_requests:1}}}});
          if(url.includes('events?'))return new Response(new ArrayBuffer(0));
          return json({});
        };
        window.fetch = async (url) => mock(url);
        st.sel.well.value='A4'; st.sel.bead.value='A5'; await st.openSession('one');
    }""")
    try:
        yield page
    finally:
        page.close()
        assert not errors


def test_pinned_numbers_curve_limits_and_replicates(page):
    assert page.evaluate("st.replicatesOf('A3')") == ["A5"]
    assert page.evaluate("st.curveFor('A5')?.model") == "4PL"
    page.evaluate("""async () => {
        st.sel.pinned.value='A3'; st.view.chainOpen.value=true;
        mount((await import('/js/views/chain.js')).Chain);
    }""")
    assert page.locator(".pinned-row .val").inner_text() == "7.06"
    page.evaluate("st.view.unit.value='ng/mL'")
    page.wait_for_function("document.querySelector('.pinned-row .val').textContent === '0.00706'")
    assert page.evaluate("""async () => {
      const c=(await import('/js/views/curves.js')).displayedCurve('A5');
      return [c.grid.x[1],c.limits.lloq,c.points[0].nominal, st.curveFor('A5').limits.lloq];
    }""") == [.1, .001, .005, 1]
    page.evaluate("st.view.scale.value='in_well'")
    page.wait_for_function("document.querySelector('.pinned-row .val').textContent === '0.00353'")


def test_channel_switch_rejects_inflight_events_and_clears_both_caches(page):
    assert page.evaluate("""async () => {
        const frame = (v) => {
          let h = JSON.stringify({fields:['rep'], wells:[{well:'A3',offset:0,n:1}]});
          h = h.padEnd(Math.ceil(h.length/4)*4);
          const data = new Uint8Array(h.length+8);
          new DataView(data.buffer).setUint32(0,h.length,true);
          data.set(new TextEncoder().encode(h),4);
          new Float32Array(data.buffer,4+h.length)[0]=v;
          return new Response(data);
        };
        const pending=[];
        window.fetch=async (url)=>url.includes('events?') ?
          new Promise(resolve=>pending.push(resolve)) : mock(url);
        const old=[st.wellEvents('A3'),st.loadPlateEvents()];
        channel='BL1-A'; await st.reload();
        window.fetch=async (url)=>url.includes('events?') ? frame(27) : mock(url);
        const current = st.wellEvents('A3');
        await st.loadPlateEvents();
        pending.forEach(resolve=>resolve(frame(50)));
        await Promise.all([...old, current]);
        const first=[st.cachedWellEvents('A3').rep[0],st.plateEvents.value.A3.rep[0]];
        channel='RL1-A'; await st.reload();
        return [...first,st.cachedWellEvents('A3'),st.plateEvents.value];
    }""") == [27, 27, None, None]


def test_corrected_bundle_and_all_replacements_are_displayed_and_sent(page):
    page.evaluate("""() => {
        const ids=Array.from({length:32},(_,i)=>'ABCDEFGH'[i%8]+(1+Math.floor(i/8)));
        const entry={id:'F2',form:'wells',values:{dilution:50,wells:ids},origins:{dilution:'you said'},
          against:Object.fromEntries(ids.map(w=>['well:'+w+':dilution',2])),
          edits:[{type:'set_wells',wells:Object.fromEntries(ids.map(w=>[w,{dilution:50}]))}],
          replaces:ids.map(well=>({well,field:'dilution',old:2,new:50}))};
        forms.setBundle({id:'B2',entries:[entry]}); mount(assist.FillBar,'bar');
        window.bodies=[];
        window.fetch=async (url,opts)=>{
          if(opts?.body)bodies.push(JSON.parse(opts.body));
          return url.endsWith('/ask') ? new Response('') : json({});
        };
    }""")
    assert page.locator(".fb-repl .repl").count() == 32
    assert page.locator("#bar details").first.evaluate("el => el.open")
    assert "H4" in page.locator(".fb-repl").inner_text()
    page.evaluate("""() => {
        forms.correctEntry(forms.bundle.value.entries[0],{dilution:8});
        assist.chat("yes");
    }""")
    assert page.locator(".fb-repl b").last.inner_text() == "1:8"
    page.locator(".fill-bar .btn.primary").click()
    ask, accept = page.evaluate("bodies")
    assert (ask["shown_bundle"], ask["shown_rev"]) == ("B2", 3)
    assert accept == {"bundle": "B2", "corrections": {"F2": {"dilution": 8}}}


def test_model_address_after_saving(page):
    page.evaluate("""() => {
        window.saved = [];
        window.checks = 0;
        window.fetch = async (url, opts) => {
            if (url.endsWith('/assistant/check')) checks++;
            if (url.endsWith('/assistant/check/results')) return json({results:[]});
            if (!url.endsWith('/assistant/config')) return mock(url);
            if (opts.method === 'PUT') saved.push(JSON.parse(opts.body).openai_compatible.url);
            if (saved.at(-1) === 'ftp://ask-box') return Response.json(
                {detail:'Use http:// or https:// for the model server address.'}, {status:400});
            const provider = 'openai_compatible';
            return json({settings:{enabled:true,provider,openai_compatible:{
                url:saved.length ? 'http://ask-box:8010/v1' : ''}},
                location_words:{outside:'leaves this computer'},
                providers:[{provider,label:'Model server',ready:true,location:'network'}]});
        };
        mount(assist.AssistantPanel);
    }""")
    page.get_by_role("button", name="Settings of the Assistant").click()
    field = page.get_by_label("Address of the model server")
    field.fill("ask-box:8010/v1")
    save = page.get_by_role("button", name="Save and switch on")
    save.click()
    assert field.input_value() == "http://ask-box:8010/v1"
    note = page.get_by_text("http:// was added")
    assert note.is_visible()
    save.click()
    assert page.evaluate("saved") == ["ask-box:8010/v1", "http://ask-box:8010/v1"]
    assert not note.is_visible()
    field.fill("ftp://ask-box")
    page.get_by_role("button", name="Check this model").click()
    assert "Use http:// or https://" in page.locator(".as-status").inner_text()
    assert page.locator(".assist-settings .loc-badge").inner_text() == "leaves this computer"
    assert page.evaluate("checks") == 0


def test_question_chips_stored_check_and_multiple_sent_requests(page):
    page.evaluate(r"""() => {
        window.fetch=async (url,opts)=>{
          if (url.endsWith('/conversation')) return json({exchanges:[{message:'Where?',text:'Choose a layout.',
            questions:[{text:'How are standards laid out?',options:['cols12-below','cols12-side-blank-top']}]}]});
          if (url.endsWith('/ask')) {
            window.body = JSON.parse(opts.body);
            const event = i => 'event: sent\ndata: '+JSON.stringify({system:'system',text:'request '+i,
              history:[{role:'user',content:'earlier '+i}], images:[],bundle:['pending '+i]})+'\n\n';
            return new Response(event(1)+event(2)+'event: done\ndata: {}\n\n');
          }
          return mock(url);
        };
        assist.assistantOn.value = true;
        mount(assist.AssistantPanel);
    }""")
    chip = page.locator(".q-options button").last
    assert "blank in row A" in chip.inner_text()
    assert "7 of 9" in page.locator(".ah-check").inner_text()
    assert "1 model request failed" in page.locator(".ah-check").inner_text()
    chip.click()
    page.get_by_text("What was sent", exact=True).click()
    assert page.locator(".sent-whole").count() == 2
    assert "earlier 1" in page.locator(".sent-whole").first.text_content()
    assert "pending 2" in page.locator(".sent-whole").last.text_content()
    assert "cols12" not in page.evaluate("body.message")


def test_start_page_uses_health_delete_and_error_status(page):
    page.evaluate("""async () => {
        window.deleted=[];
        window.fetch=async (url, opts={})=>{
          if (url.endsWith('/health')) return json({application:"Lab",version:"1.23"});
          if (url.endsWith('/sessions') && opts.method === 'POST') return json({id:"new"});
          if (url.endsWith('/sessions')) return json({sessions:[{id:'old',name:'Test session'}]});
          if (url.endsWith('/progress')) return json({status:"error"});
          if (opts.method==='DELETE')deleted.push(url);
          return json({path:''});
        };
        mount((await import('/js/views/start.js')).StartView);
    }""")
    button = page.get_by_role("button", name="Delete session Test session")
    page.once("dialog", lambda dialog: dialog.dismiss())
    button.click()
    assert page.evaluate("deleted") == []
    page.once("dialog", lambda dialog: dialog.accept())
    button.click()
    assert page.evaluate("deleted") == ["/api/sessions/old"]
    assert page.locator(".app-title").inner_text() == "Lab"
    assert page.locator(".app-version").inner_text() == "v1.23"
    page.get_by_text("Open the demonstration plate", exact=True).click()
    assert "could not be opened" in page.locator(".start-progress .error-text").inner_text()


def test_panel_units_and_top_edits_follow_accept_all(page):
    page.evaluate("""async () => {
        st.view.step.value='plate';
        forms.plateTab.value='panel';
        forms.setBundle({id:'B8',entries:[{form:'panel',id:'F5',values:{name:'test',step:4,levels:8,
          unit:'pg/mL',beads:[{id:'A5',analyte:'IL-4',top:10000}]},
          origins:{'A5.top':'you said'},against:{'bead:A5:top':8000}}]});
        window.fetch=async (url,opts)=>{
          if (url.endsWith('/accept')) window.accepted=JSON.parse(opts.body);
          return mock(url);
        };
        mount((await import('/js/views/plate.js')).PlateView);
        mount(assist.FillBar,'bar');
    }""")
    top = page.locator('input[data-field="top"]').first
    page.wait_for_function("""document.querySelector('input[data-field="top"]')?.value === '10000'""")
    page.locator('select[data-field="unit"]').select_option('ng/mL')
    assert top.input_value() == "10"
    top.fill("8.5")
    assert "8.50 ng/mL" in page.locator("#bar").inner_text()
    page.locator(".fill-bar .btn.primary").click()
    values = page.evaluate("accepted.corrections.F5")
    assert values["unit"] == "ng/mL" and float(values["beads"][0]["top"]) == 8.5


def test_proposal_labels_describe_each_choice(page):
    for preset in ("stricter", "usual"):
        for which in ("all", "main", "other"):
            labels = page.evaluate("""async ([preset,which]) => {
                const {T} = await import('/js/lang.js');
                return [T.assist.actions.set_limits({edits:[{preset}]}),
                  T.assist.actions.choose_population({bead:'B6',well:'H2',edits:[{which}]})];
            }""", [preset, which])
            assert preset in labels[0]
            assert all(x in labels[1] for x in (which, "B6", "H2"))


def test_manual_unit_changes_preserve_typed_measurements(page):
    page.evaluate("""async () => {
        st.view.step.value='plate';
        forms.plateTab.value='panel';
        forms.setBundle({id:'B9',entries:[{form:'panel',id:'F7',values:{name:'test',step:4,levels:8,
          unit:'ng/mL',top_confirmed:true,beads:[{id:'A5',analyte:'IL-4',top:10}]},
          origins:{'A5.top':'you said'},against:{'bead:A5:top':8000}}]});
        mount((await import('/js/views/plate.js')).PlateView);
        mount(assist.FillBar,'bar');
    }""")
    top = page.locator("input[data-field=top]").first
    unit = page.locator("select[data-field=unit]")
    page.wait_for_function("document.querySelector('input[data-field=top]')?.value === '10'")
    for raw, expected in [("0,125", 125), ("2,5", 2500), ("0.125", 125), ("1,234.5", 1234500), ("1.234,5", 1234500), ("3,75", 3750)]:
        top.fill(raw)
        unit.select_option("pg/mL")
        assert float(top.input_value()) == pytest.approx(expected)
        assert page.evaluate("forms.corrections.value.F7.top_confirmed") is False
        unit.select_option("µg/mL")
        assert float(top.input_value()) == pytest.approx(expected/1e6)
        unit.select_option("ng/mL")
        assert float(top.input_value()) == pytest.approx(expected/1000)


def test_correcting_separately_prepared_fields_updates_their_own_entries(page):
    for forms_order in (["matrix", "dilution"], ["dilution", "matrix"]):
        patches = page.evaluate("""fields => {
            const entries = fields.map((key,i) => {
                const row = {[key]:key === 'matrix' ? 'serum' : 50};
                return {id:key, form:'wells', values:{wells:['A3'],...row}, against:{}, origins:{},
                  edits:[{type:'set_wells',wells:{A3:row}}]};
            });
            forms.setBundle({id:'B'+fields[0],entries});
            forms.correctWells(['A3'],'dilution',8);
            forms.correctWells(['A3'],'matrix','plasma');
            return forms.corrections.value;
        }""", forms_order)
        for field, value in (("dilution", 8), ("matrix", "plasma")):
            assert patches[field] == {"by_well": {"A3": {field: value}}}


def test_imported_series_heading_fits_the_panel_column(page):
    for stylesheet in ("tokens", "app", "looks"):
        page.add_style_tag(path=WEB / "css" / (stylesheet + ".css"))
    page.evaluate("""async () => {
        const {T} = await import('/js/lang.js');
        const root = document.querySelector('#app');
        root.innerHTML = '<table class="data panel-table"><thead><tr><th>Bead</th><th>Analyte</th><th></th></tr></thead></table>';
        root.querySelector('th:last-child').textContent = T.plate.concList("pg/mL");
    }""")
    for width in (330, 363, 580):
        assert page.evaluate("""w => {
            document.querySelector('#app').style.width = w + 'px';
            const heading = document.querySelector('.panel-table th:last-child');
            return heading.scrollWidth <= heading.clientWidth + 1;
        }""", width)


def test_bar_summarizes_derived_changes_and_lists_members_in_plain_text(page):
    page.evaluate("""() => {
        const changes = [
          {form:'gates',field:'gates B',old:{cx:10},new:{cx:20,angle:5}},
          {form:'bands',field:'bands B4',old:null,new:{hi:20,lo:10}},
          {form:'bands',field:'bands B3',old:null,new:{hi:30,lo:20}},
          {form:'panel',field:'beads',old:[],new:['B4','B3']},
          {well:'A3',field:'gates',old:{B:{cx:25}},new:null},
          {well:'A4',field:'bands',old:{B4:[1,2]},new:null}];
        forms.setBundle({id:'B2',entries:[{form:'panel',id:'F1',values:{name:'Test',unit:'pg/mL'},
          origins:{unit:'usual value'},replaces:changes}]});
        mount(assist.FillBar,'bar');
    }""")
    text = page.locator(".fb-repl").inner_text()
    assert text.lower().count("the ovals and bands of the plate will be derived again") == 1
    assert "B4, B3" in text and "A3" in text and "A4" in text
    assert not any(c in text for c in "{}[]") and "cx" not in text


def test_bar_separators_stay_with_the_preceding_value(page):
    page.evaluate("""() => {
        forms.setBundle({id:'B2',entries:[{form:'panel',id:'F1',values:{name:'Test ',unit:'pg/mL',levels:8},
          origins:{unit:'usual value'}}]});
        mount(assist.FillBar,'bar');
    }""")
    assert " ;" not in page.locator(".fb-items").inner_text()
    items = page.locator(".fb-item").all_text_contents()
    assert all(s.rstrip().endswith(";") for s in items[:-1])


@pytest.mark.parametrize("method", ["new", "undo"])
@pytest.mark.parametrize("visible", [True, False])
def test_reset_drops_mounted_and_hidden_drafts_from_next_request(page, method, visible):
    page.evaluate("""async () => {
        st.view.step.value='plate';
        st.state.value={...st.state.value,can_undo:true};
        forms.plateTab.value='panel';
        window.fetch=async (url,opts)=>{
          if(url.endsWith('/conversation'))return json({exchanges:[{message:'before',text:'Previous'}]});
          if(url.endsWith('/ask')){window.sent=JSON.parse(opts.body);return new Response('');}
          if(url.endsWith('/undo'))return json({state:{rev:4,session:{wells:{}}}});
          return mock(url);
        };
        mount(assist.AssistantPanel);
        mount((await import('/js/views/plate.js')).PlateView,'bar');
        forms.setBundle({id:'B8',entries:[{form:'panel',id:'F5',values:{name:'test',step:4,levels:8,
          unit:'pg/mL',beads:[{id:'A5',analyte:'IL-4',top:10000}]},
          origins:{'A5.top':'you said'},against:{'bead:A5:top':8000}}]});
    }""")
    page.wait_for_function("forms.formDraft.value.panel?.beads[0]?.top == 10000")
    page.locator("input[data-field=top]").first.fill("8888")
    page.locator("textarea.ask-field").fill("do not send")
    if not visible:
        page.evaluate("forms.plateTab.value='wells'")
        page.locator("input[data-field=top]").first.wait_for(state="detached")
    page.evaluate("""() => {
        for(const key of ['wells','channels','session','standards']) forms.publishDraft(key,{value:'stale'});
        forms.askField('wells','matrix');
    }""")
    if method == "new":
        page.get_by_role("button", name="New conversation").click()
    else:
        page.evaluate("st.undo()")
    page.wait_for_timeout(160)
    page.evaluate("assist.chat('start again')")
    body = page.evaluate("sent")
    assert not body.get("shown_bundle") and not body.get("corrections")
    assert body["view"]["draft"] == {}
    assert page.locator("textarea.ask-field").input_value() == ""
    assert page.evaluate("!forms.fieldAsk.value && !forms.fillQueue.value.length && !forms.filled.value.length")
    assert not page.locator("input[data-field=top]").evaluate_all("els => els.some(e=>!!e.value)")


def _load_styles(page):
    page.add_style_tag(content=(WEB / "fonts/fonts.css").read_text().replace('url("ibm-', 'url("/fonts/ibm-'))
    for sheet in ("tokens", "app", "looks"):
        page.add_style_tag(path=WEB / "css" / f"{sheet}.css")


@pytest.fixture
def branded_page(page):
    page.route("**/img/*.webp", lambda route: route.fulfill(
        path=WEB / urlsplit(route.request.url).path.lstrip("/"), content_type="image/webp"))
    page.emulate_media(reduced_motion="reduce")
    page.set_viewport_size({"width": 1280, "height": 800})
    _load_styles(page)
    return page


def test_start_page_shows_the_lab_illustration_and_package_version(branded_page):
    from legendplex_analyzer import __version__

    page = branded_page
    page.evaluate("""async version => {
        window.fetch=async url => url.endsWith('/health') ? json({version}) : mock(url);
        mount((await import('/js/views/start.js')).StartView);
    }""", __version__)
    assert page.locator(".app-version").inner_text() == f"v{__version__}"
    assert page.locator(".app-title").inner_text() == "LegendPlex Analyzer"
    assert page.locator(".app-line").inner_text() == "From beads to concentrations"
    assert page.get_by_text("Stanic Lab", exact=True).is_visible()
    assert page.get_by_text("Internal-use software of the Stanic Lab", exact=True).is_visible()
    logo = page.get_by_role("img", name="Stanic Lab science badger")
    assert logo.is_visible()
    assert logo.evaluate("async img => { await img.decode(); return img.naturalHeight; }") == 640


def test_wordmark_visible_on_every_step(branded_page):
    page = branded_page
    page.evaluate("""async () => {
        history.replaceState(null, '', '/#code=test');
        window.fetch = async url => {
            if (url.endsWith('/access')) return json({token:'test'});
            if (url.includes('/ridges?')) return json({x:[1, 5], wells:[]});
            return mock(url);
        };
        st.plateEvents.value = {};
        await import('/js/main.js');
        await document.fonts.ready;
    }""")
    for step in ("Plate", "Gates", "Signals", "Curves", "Results"):
        page.locator(".steps .step", has_text=step).click()
        page.wait_for_selector(f'.app[data-step="{step.lower()}"]')
        title = page.locator(".topbar .brand-name")
        assert title.inner_text() == "StanicLab · LegendPlex Analyzer"
        assert title.is_visible()
        assert title.evaluate("e => e.scrollWidth <= e.clientWidth")
        mark = title.locator("img")
        assert mark.is_visible()
        assert mark.evaluate("async img => { await img.decode(); return [img.naturalWidth, img.naturalHeight]; }") == [96, 96]


@pytest.mark.parametrize("width,height", [(1440, 900), (2304, 1440)])
def test_layout_choices_and_suggestions_wrap_inside_the_assistant(page, width, height):
    page.set_viewport_size(dict(width=width, height=height))
    _load_styles(page)
    page.evaluate("""() => {
        window.fetch=async url => url.endsWith('/conversation') ?
          json({exchanges:[{message:'Standards',text:'Which layout?',questions:[{text:'Which arrangement?',
            options:['cols12-side-top-first','cols12-side-blank-top']}]}]}) : mock(url);
        st.view.step.value='plate';
        mount(assist.AssistantPanel);
        document.querySelector('#app').style.cssText='width:22rem;height:90vh;display:flex';
        document.querySelector('aside').style.width='100%';
    }""")
    page.locator(".q-options button").first.wait_for(state="attached")
    page.evaluate("""async () => {
        document.querySelector('.sugg-btn').textContent='Explain ' + 'IL6'.repeat(32);
        await document.fonts.ready;
    }""")
    for btn in page.locator(".q-options button, .sugg-btn").all():
        assert btn.evaluate("""b => b.scrollWidth <= b.clientWidth + 1 && b.scrollHeight <= b.clientHeight + 1 &&
            b.getBoundingClientRect().right <= b.parentElement.getBoundingClientRect().right + 1"""), btn.text_content()


def test_whole_preset_labels_fit_at_1440(page):
    page.set_viewport_size(dict(width=1440, height=900))
    _load_styles(page)
    page.evaluate("""async () => {
        window.fetch=async url => url.endsWith('/plate/presets') ?
          json({presets:{'cols12-side-blank-top':'1','cols12-side-top-first':'2','cols12-below':'3','rowsAB-below':'4'}}) :
          mock(url);
        st.view.step.value='plate';
        document.getElementById('app').style.width='1030px';
        mount((await import('/js/views/plate.js')).PlateView);
    }""")
    page.locator("select[data-field=preset] option").last.wait_for(state="attached")
    assert page.locator("select[data-field=preset]").evaluate("""async el => {
        await document.fonts.ready;
        const c = document.createElement('canvas').getContext('2d'), s = getComputedStyle(el);
        c.font = s.fontWeight + ' ' + s.fontSize + ' ' + s.fontFamily;
        const room = el.clientWidth - parseFloat(s.paddingLeft) - parseFloat(s.paddingRight) - 20;
        return el.clientWidth < 389 && el.options.length===4 && Array.from(el.options).every(o=>c.measureText(o.text).width <= room);
    }""")


def test_streamed_answer_populates_bar_and_late_answer_cannot_restore_it(page):
    page.evaluate(r"""() => {
        window.fetch = async (url, opts) => {
            if (!url.endsWith('/ask')) return mock(url);
            const entry = {id:'F4',form:'wells',values:{wells:['A3'],matrix:'serum'},origins:{matrix:'you said'}};
            const answer = {answer:{bundle:{id:'B4',entries:[entry]}}};
            const response = new Response('event: answer\ndata: '+JSON.stringify(answer)+'\n\n');
            if (JSON.parse(opts.body).message==='late') await new Promise(resolve=>window.finish=resolve);
            return response;
        };
        mount(assist.FillBar,'bar');
        assist.chat('first');
    }""")
    page.wait_for_function("document.querySelector('#bar').innerText.includes('serum')")
    page.evaluate("assist.chat('late')")
    page.wait_for_function("window.finish !== undefined")
    page.evaluate("""async () => {
        st.state.value={...st.state.value,can_undo:true};
        await st.undo();
        finish();
    }""")
    page.wait_for_timeout(100)
    assert page.evaluate("forms.bundle.value === null")


def test_corrected_numbers_in_the_bar_and_plate_preview_use_the_same_convention(page):
    readings = page.evaluate("""() => {
        const numbers = ['1.000', '1.250.000', '0,125', '12,25', '2,500', '1.250,25', '1 250,25'];
        const entry = {form:'wells', values:{wells:['A3'], dilution:'12,25'}};
        forms.setBundle({id:'B7', entries:[entry]});
        const preview = forms.bundleWells(forms.bundle.value, {});
        mount(assist.FillBar, 'bar');
        return [numbers.map(forms.panelNumber), preview.A3.dilution];
    }""")
    assert readings == [[1, 1250000, .125, 12.25, 2500, 1250.25, 1250.25], 12.25]
    assert "1:12.25" in page.locator(".fb-items").inner_text()
