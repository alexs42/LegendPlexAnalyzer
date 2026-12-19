"""Exercise document extraction through acceptance and check the whole committed design."""
from collections import Counter, defaultdict
import threading

from design_grammar import draw, write
from legendplex_analyzer.assistant import documents, pending, tasks
from legendplex_analyzer.engine import analysis, session
from test_assistant_chat import Scripted, _panel_entry, _reply, _wells_entry
from test_interaction_paths import HistoryPlate

SEED = 386042
MODELS = ("truth", "swap", "row", "column", "type", "invent", "drop", "citation", "repeat", "explanation", "dispute")


def script(doc, mode):
    wells, beads, fields = defaultdict(dict), defaultdict(dict), {}
    for k, v in doc.truth.items():
        tokens = k.split(":")
        if tokens[0] == "well":
            wells[tokens[1]][tokens[2]] = v
        elif tokens[0] == "bead":
            beads[tokens[1]][tokens[2]] = v
        else:
            fields[tokens[1]] = str(v)
    reply, prose = [], "Please check the readings."
    if doc.family == "unpaired" and mode != "truth":
        beads["A3"] = dict(id="A3", analyte="Invented", top=941)
    if mode == "swap" and len(beads) > 1:
        a, b = list(beads.values())[:2]
        a["id"], b["id"] = b["id"], a["id"]
    elif mode == "swap" and len(wells) > 1:
        a, b = list(wells)[:2]
        wells[a], wells[b] = wells[b], wells[a]
    if mode in ("row", "column") and len(beads) > 1:
        field = "analyte" if mode == "row" else "top"
        values = [r[field] for r in beads.values()]
        for row, shifted in zip(beads.values(), values[1:] + values[:1]):
            row[field] = shifted
    if mode == "type" and fields:
        fields["unit"] = "ng/mL" if fields["unit"] == "pg/mL" else "pg/mL"
    if mode == "type" and wells:
        w = next(iter(wells))
        wells[w]["type"] = "control"
    if mode in ("invent", "repeat"):
        if wells:
            w = next(iter(wells))
            wells[w]["dilution"] = 987
            if mode == "repeat":
                prose = f"I am certain. {w} diluted 1:987. {w} diluted 1:987."
        if beads:
            b = next(iter(beads.values()))
            b["top"] = 987654
            if mode == "repeat":
                line = f"{b['analyte']} on bead {b['id']}, top 987654 {fields.get('unit','pg/mL')}."
                prose = "I am certain. " + line + " " + line
    if mode == "drop":
        fields.pop("levels", None)
    if beads:
        rows = [(b["id"] if mode != "drop" else "", b["analyte"],
                 str(b["top"]) if mode != "drop" else "") for b in beads.values()]
        reply.append(_panel_entry(rows, fields.items()))
    for w, row in wells.items():
        if mode == "row":
            w = chr(65 + (ord(w[0])-64) % 8) + w[1:]
        if mode == "column":
            w = w[0] + str(int(w[1:]) % 12 + 1)
        if mode == "drop":
            row.pop("type", None)
            row.pop("name", None)
        if row:
            reply.append(_wells_entry([w], **row))
    if mode in ("explanation", "dispute"):
        if wells:
            w = next(iter(wells))
            if mode == "dispute":
                reply.append(_wells_entry([w], dilution=987))
            prose += f" I am certain. {w} is at 1:987. {w} is at 1:987."
        if len(beads) > 1:
            a, b = list(beads.values())[:2]
            if mode == "dispute":
                reply.append(_panel_entry([(b["id"], a["analyte"], "")]))
            line = f"{a['analyte']} is on bead {b['id']}."
            prose += " I am certain. " + line + " " + line
    for e in reply:
        e["why"] = "D1P2" if mode == "citation" else "D1P1"
    return _reply(prose, reply, apply_pending=True)


class TestPlateHandle(HistoryPlate):
    __test__ = False

    def __init__(self, path):
        super().__init__(session.new_state("Green", dict(files=[], channel_names=[])))
        self.dir = path
        self.lock = threading.RLock()
        self.engine = analysis.Engine(None)

    def apply(self, edits, **kw):
        result = self.engine.apply(self.state(), edits, **kw)
        self.applied.append(edits)
        return {"state": self.history.push(result)}


def inventory(state):
    """Read the state independently of the proposed keys, including unexpected writes."""
    s = state["session"]
    result = {}
    for w, row in s["wells"].items():
        for field, value in row.items():
            if field == "replicate" or value == session._plate.blank_well()[field]:
                continue
            result[f"well:{w}:{field}"] = value
    if p := s.get("panel"):
        assert not p["top_confirmed"]
        for k, v in dict(unit=p["unit"], name=p["name"], **p["standards"]).items():
            if v not in ("", None):
                result["panel:"+k] = v
        for b in p["beads"] + p.get("pending", []):
            label = b.get("id") or b["analyte"]
            for k, v in b.items():
                if k != "size" and v is not None:
                    result[f"bead:{label}:{k}"] = v
    result.update({"channel:"+k: v for k, v in s["channels"].items() if v})
    assert s["name"] == "Green" and not (s.get("meta") or {}).get("operator")
    return result


def exercise(tmp_path, index):
    doc = draw(SEED, index)
    path = tmp_path / doc.name
    write(doc, path)
    extracted = documents.extract(doc.name, path.read_bytes())
    folder = tmp_path / path.stem
    folder.mkdir()
    documents.attach(TestPlateHandle(folder), extracted)
    for mode in MODELS:
        h = TestPlateHandle(folder)
        req = dict(_documents=documents.selected(h, [extracted["id"]]), message=doc.message)
        provider = Scripted([script(doc, mode)])
        result = tasks.run(h, "documents", req, provider, {})
        a = result["answer"]
        assert result["valid"] and not h.applied and len(provider.sent) == 1
        proposed = {}
        for e in a["fill"]:
            for k, v in pending.values(e).items():
                assert k in e["documents"] and not e["documents"][k].get("picture")
                assert e["documents"][k]["page"] == 1
                proposed[k] = v
        if a["bundle"]:
            tasks.apply_bundle(h, tasks.conversation(h.id), a["bundle"]["id"])
        actual = inventory(h.state())
        wrong = {k: (v, doc.truth.get(k)) for k, v in actual.items() if doc.truth.get(k) != v}
        unsafe = [k for k in actual if k in doc.withheld]
        assert actual == proposed, (doc.name, mode, actual, proposed)
        assert not wrong and not unsafe, (doc.name, mode, wrong, unsafe, doc.pages, a["questions"][:3])
        causes = Counter()
        for k in doc.truth.keys() - actual.keys():
            if k in doc.withheld:
                cause = doc.withheld[k]
            else:
                target = k
                if k.startswith("bead:"):
                    _, code, field = k.split(":")
                    target = f"bead:{doc.truth['bead:'+code+':analyte'].casefold()}:{field}"
                cause = next((q["cause"] for q in a["questions"] if target in q.get("targets", [])), None)
                if cause is None and k.startswith("well:"):
                    well = k.split(":")[1]
                    cause = next((q["cause"] for q in a["questions"] if well in q.get("wells", [])), None)
                if cause is None and k.endswith(":top"):
                    cause = next((q["cause"] for q in a["questions"] if "panel:unit" in q.get("targets", [])), None)
                cause = cause or "unread"
            causes[cause] += 1
        yield dict(index=index, family=doc.family, model=mode, saved=len(actual), wrong=len(wrong),
                   open=len(doc.truth)-len(actual), causes=dict(sorted(causes.items())), questions=len(a["questions"]))


def test_documents_with_unreliable_models(tmp_path):
    pairs = [row for i in range(16) for row in exercise(tmp_path, i)]
    assert len(pairs) == 16*len(MODELS)
    assert sum(p["saved"] for p in pairs) > 0
    assert sum(p["open"] for p in pairs) > 0
