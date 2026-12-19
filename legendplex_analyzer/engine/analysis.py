"""The engine: from the session state and the events to the complete analysis.

`Engine.compute(state)` returns the `analysis` object that the interface draws (gates of every well, signals,
curves, concentrations, samples, summaries, dilutions, review items and guidance). Each stage is cached on a hash
of exactly the inputs it depends on: the gating of a well on its events and gates, its signals on its gating and
the signal settings, a curve on the signals of its standard wells and the curve settings. A change to a curve
therefore does not repeat the gating, and a gate edit on one sample well recomputes that well only.

`Engine.resolve` completes edits whose result depends on the data (automatic gates, refitted ovals and bands,
closing a review item) before they are applied, and `Engine.apply` applies a list of edits as one atomic step.
`Engine.compute` never raises because of the data: what cannot be computed is reported in the review list.
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import threading
from collections import OrderedDict

import numpy as np

from . import GATING_ALGORITHM, curves as _curves, gating as _gating, panels as _panels, plate as _plate, quant as _quant
from . import review as _review, session as _session, signals as _signals, survey as _survey

log = logging.getLogger(__name__)


def _h(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()[:20]


_PLAIN = (str, int, bool, type(None))


def clean(o):
    """JSON-safe copy: numbers that are not finite become None, numpy types become Python types."""
    t = type(o)
    if t is dict:
        return {(k if type(k) is str else str(k)): (v if type(v) in _PLAIN else clean(v)) for k, v in o.items()}
    if t is list or t is tuple:
        return [v if type(v) in _PLAIN else clean(v) for v in o]
    if t is float:
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, np.ndarray):
        return [clean(v) for v in o.tolist()]
    if isinstance(o, (np.floating, float)):
        f = float(o)
        return f if math.isfinite(f) else None
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.bool_):
        return bool(o)
    return o


class _LRU(OrderedDict):
    def __init__(self, size: int):
        super().__init__()
        self.size = size

    def get(self, k, default=None):
        if k in self:
            self.move_to_end(k)
            return self[k]
        return default

    def put(self, k, v):
        self[k] = v
        self.move_to_end(k)
        while len(self) > self.size:
            self.popitem(last=False)


def curve_key(bead: str, set_: str) -> str:
    return bead if set_ == "1" else f"{bead}@{set_}"


class Engine:
    """Analysis of one plate. `provider` is an `importer.EventsProvider` (or any object with `ensure`, `arrays`, `key`)."""

    def __init__(self, provider, n_boot: int = 1000, strict: bool = False):
        self.provider = provider
        self.n_boot = int(n_boot)
        self.strict = strict
        self._lock = threading.RLock()
        self._struct = _LRU(4)
        self._medians = _LRU(4096)
        self._consts = _LRU(16)
        self._conccache = _LRU(20000)
        self._finished = _LRU(256)
        self._sumcache = _LRU(20000)
        self._gatecache = _LRU(1024)
        self._sigcache = _LRU(4096)
        self._fits = _LRU(512)
        self._analysis = _LRU(8)
        self._ctx = _LRU(4)
        self._mode = "full"
        self._in_compute = False

    # ------------------------------------------------------------------------------------------
    # Data access
    # ------------------------------------------------------------------------------------------
    def _well_files(self, s: dict) -> dict[str, dict]:
        return {r["well"]: r for r in s["source"].get("files", []) if r.get("well")}

    def _ready_channels(self, s: dict) -> bool:
        ch = s["channels"]
        return all(ch.get(r) for r in ("fsc", "ssc", "classification", "reporter"))

    def _arrays(self, s: dict, well: str) -> dict:
        rec = self._well_files(s).get(well)
        if not rec:
            return {}
        return self.provider.arrays(rec["file"])

    def _ensure(self, s: dict) -> None:
        if self._ready_channels(s):
            self.provider.ensure(s["channels"])

    # ------------------------------------------------------------------------------------------
    # Automatic gates
    # ------------------------------------------------------------------------------------------
    def _structure(self, s: dict) -> dict:
        classes = list(_panels.classes(s["panel"]))
        wf = self._well_files(s)
        key = _h([self.provider.key(), sorted(wf), [wf[w]["file"] for w in sorted(wf)], classes, bool(s["gating"].get("swap_sizes"))])
        # the structure belongs to the plate's events, so it is kept with the provider and shared by every engine on it
        shared = getattr(self.provider, "_structure_cache", None)
        if shared is None:
            shared = _LRU(4)
            try:
                self.provider._structure_cache = shared
            except AttributeError:
                shared = self._struct
        self._struct = shared
        st = self._struct.get(key)
        if st is None:
            data = {}
            for w in sorted(wf):
                a = self.provider.arrays(wf[w]["file"])
                if a and "fsc" in a:
                    data[w] = {"fsc": a["fsc"], "ssc": a["ssc"], "cls": a["cls"]}
            st = _gating.structure(data, len(classes), swap=bool(s["gating"].get("swap_sizes")))
            st["classes"] = classes
            self._struct.put(key, st)
        return st

    def files(self, s: dict) -> dict:
        """What the event files show, before and after a panel is chosen (analysis.files; see survey.py)."""
        ch = s["channels"]
        wf = self._well_files(s)
        if not wf:
            return {"clusters": [], "panels": [], "panel_fits": None, "shifted": [], "text": "No event files were read."}
        if not all(ch.get(r) for r in ("fsc", "ssc", "classification")):
            return {"clusters": [], "panels": [], "panel_fits": None,
                    "text": "Choose the forward scatter, side scatter and classification channels to see the bead clusters."}
        if not self._ready_channels(s):
            self.provider.ensure(ch)
        swap = bool(s["gating"].get("swap_sizes"))
        key = _h([self.provider.key(), sorted(wf), [wf[w]["file"] for w in sorted(wf)], swap])
        cache = getattr(self.provider, "_survey_cache", None)
        if cache is None:
            cache = _LRU(4)
            try:
                self.provider._survey_cache = cache
            except AttributeError:
                pass
        raw = cache.get(key)
        if raw is None:
            data = {}
            for w in sorted(wf):
                a = self.provider.arrays(wf[w]["file"])
                if a and "fsc" in a and "cls" in a:
                    data[w] = {"fsc": a["fsc"], "ssc": a["ssc"], "cls": a["cls"]}
            raw = _survey.survey(data, swap=swap)
            cache.put(key, raw)
        return _survey.describe(raw, _survey.library(), s.get("panel"))

    def _auto(self, s: dict, only_class: str | None = None, with_bands: bool = True,
              fixed: dict | None = None) -> tuple[dict, dict, str]:
        """Automatic plate gates and bands. Returns (gates per class, bands per bead, message).

        `fixed` gives plate ovals to keep (those the operator drew): their bands are derived inside them."""
        st = self._structure(s)
        g = s["gating"]
        classes = st["classes"]
        gates, msgs = _gating.plate_gates(st, float(g["tightness"]), float(g["margin"]))
        for k, c in enumerate(classes):
            if fixed and c in fixed and k < len(gates):
                gates[k] = _gating.Ellipse.from_dict(fixed[c])
        messages = list(st["messages"]) + msgs
        out_g, out_b = {}, {}
        cls_ids = _panels.classes(s["panel"])
        wf = self._well_files(s)
        per_class = {}
        for k, c in enumerate(classes):
            if k >= len(gates) or gates[k] is None:
                if not only_class or c == only_class:
                    messages.append(f"No oval could be derived for size class {c}; place it by hand.")
                continue
            e = gates[k]
            loc = st["locators"][k]
            rec = e.to_dict()
            rec.update({"ref": loc["ref"], "locator": {"cx": loc["cx"], "cy": loc["cy"], "cov": loc["cov"], "d2": loc["d2"]},
                        "bead_threshold": st["threshold"], "tightness": float(g["tightness"]), "margin": float(g["margin"]),
                        "provenance": "automatic", "algorithm": GATING_ALGORITHM, "inputs": self.provider.key(),
                        "order_axis": st["axis"]})
            prof = ((st.get("_radial") or {}).get(k) or {}).get("radial")
            if prof is not None:
                # the radial density profile of the pooled cluster: a new tightness or margin is cut from it directly
                rec["profile"] = {"center": np.asarray(prof[0]).tolist(), "cov": np.asarray(prof[1]).tolist(),
                                  "density": np.asarray(prof[2]).tolist(), "d2": np.asarray(prof[3]).tolist()}
            if not with_bands:
                old = s["gates"]["plate"].get(c) or {}
                if old.get("bands_info"):
                    rec["bands_info"] = old["bands_info"]
                if not only_class or c == only_class:
                    out_g[c] = rec
                continue
            # bands from the events inside this oval in every well
            per_well = []
            off = np.array([e.cx, e.cy]) - np.array(loc["ref"])
            for w in sorted(wf):
                a = self.provider.arrays(wf[w]["file"])
                if not a or "fsc" not in a:
                    continue
                m = st["medians"][k].get(w)
                cov = np.asarray(loc["cov"])
                if m is not None and _gating.shift_ok(m, loc["ref"], cov, float(g["max_shift"]), float(g["max_shift_sd"])):
                    ew = e.moved_to(m[0] + off[0], m[1] + off[1])
                else:
                    ew = e
                inside = ew.contains(a["fsc"], a["ssc"]) & (a["cls"] >= st["threshold"])
                v = a["cls"][inside].astype(np.float64)
                per_well.append(np.log10(v[v > 0]))
            per_class[c] = (per_well, cls_ids[c])
            out_g[c] = rec
        if with_bands and per_class:
            # one ladder stretch for all size classes, read on the same channel
            derived = _gating.derive_plate_bands(per_class)
            for c, (bands, info) in derived.items():
                out_g[c]["bands_info"] = clean(info)
                if only_class and c != only_class:
                    continue
                for b, v in bands.items():
                    out_b[b] = {"lo": v["lo"], "hi": v["hi"], "provenance": "automatic" if v["found"] else "automatic, predicted from the ladder",
                                "found": v["found"], "algorithm": GATING_ALGORITHM,
                                "sd": float(v["sd"]) if v.get("sd") is not None and math.isfinite(v["sd"]) else None}
            if only_class:
                out_g = {c: r for c, r in out_g.items() if c == only_class}
        return out_g, out_b, " ".join(m for m in messages if m)

    # ------------------------------------------------------------------------------------------
    # Resolving and applying edits
    # ------------------------------------------------------------------------------------------
    def resolve(self, state: dict, edit: dict, before: dict | None = None) -> dict:
        """Complete an edit whose result depends on the data. Other edits are returned unchanged.

        `before` is the state at the start of a batch of edits: a resolution may name an item that the earlier edits of
        the same batch have just answered (the item from which the operator took the action)."""
        with self._lock:
            s = state["session"]
            t = edit.get("type")
            e = dict(edit)
            needs_data = t in ("auto_gate", "refit_gate", "refit_band") or (
                t == "set_gating" and any(k in e and e[k] != s["gating"].get(k) for k in ("tightness", "margin", "swap_sizes")))
            if needs_data:
                if not _panels.usable(s.get("panel")):
                    raise _session.EditError("Choose the bead panel first, with the code of at least one bead; the gates depend on it.")
                if not self._ready_channels(s):
                    raise _session.EditError("Choose the scatter and classification channels first.")
                self._ensure(s)
            if t == "auto_gate" and "gates" not in e:
                kept = {c: rec for c, rec in s["gates"]["plate"].items() if rec and rec.get("provenance") == "operator"} \
                    if e.get("keep_operator") else {}
                g, b, msg = self._auto(s, fixed=kept)
                if kept:
                    # ovals drawn by the operator for the plate stay; the bands of their beads are derived inside them,
                    # and bands the operator set for the plate stay as they are
                    for c, rec in kept.items():
                        if c in g:
                            g[c] = dict(g[c], **{k: rec[k] for k in ("cx", "cy", "rx", "ry", "angle")}, provenance="operator")
                    b.update({bid: v for bid, v in s["bands"]["plate"].items() if v and v.get("provenance") == "operator"})
                e.update({"gates": g, "bands": b, "message": msg})
                tmp = copy.deepcopy(s)
                tmp["gates"]["plate"] = g
                tmp["gates"].pop("constants", None)
                tmp["bands"]["plate"] = b
                ctx = {}
                self._gate_wells(tmp, ctx)
                w_cof, ratio, noise = self._plate_constants(tmp, ctx, self._well_files(tmp))
                e["constants"] = {"reporter_cofactor": w_cof, "noise_sd": noise, "pulse_ratio": {str(k): v for k, v in ratio.items()},
                                  "algorithm": GATING_ALGORITHM}
            elif t == "set_gating" and needs_data and "gates" not in e:
                tmp = copy.deepcopy(s)
                tmp["gating"].update({k: e[k] for k in ("tightness", "margin", "swap_sizes", "max_shift", "max_shift_sd") if k in e})
                fast = self._gates_from_profiles(tmp) if "swap_sizes" not in e else None
                g, b, msg = fast if fast is not None else self._auto(tmp, with_bands="swap_sizes" in e)
                e["gates"] = g
                if "swap_sizes" in e:
                    e["bands"] = b
                else:
                    e["bands"] = s["bands"]["plate"] or b
            elif t == "refit_gate" and "gate" not in e and "ellipses" not in e and "ellipses_by_size" not in e:
                size = str(e.get("size", "")).upper()
                scope = e.get("scope", "plate")
                if scope == "plate":
                    # the bands stay as they are, and so do the findings about them (a missing bead stays reported)
                    g, _b, msg = self._auto(s, only_class=size, with_bands=False)
                    if size not in g:
                        raise _session.EditError(f"No oval could be derived for size class {size}. {msg}")
                    new = _gating.Ellipse.from_dict(g[size])
                    for c_, rec_ in s["gates"]["plate"].items():
                        if c_ != size and rec_ and rec_.get("cx") is not None and _gating.overlaps(new, _gating.Ellipse.from_dict(rec_)):
                            raise _session.EditError(f"The plate oval of size class {size} fitted again would overlap the plate oval of size "
                                                     f"class {c_}. Move or redraw the oval of size class {c_} first, or draw this oval by hand.")
                    e["gate"] = g[size]
                else:
                    e.update(self._refit_wells(state, scope if isinstance(scope, list) else [scope], size, bands=bool(e.get("bands"))))
            elif t == "refit_band" and "band" not in e:
                bead = e.get("bead")
                scope = e.get("scope", "plate")
                size = _panels.bead(s["panel"], bead)["size"]
                if scope == "plate":
                    _g, b, msg = self._auto(s, only_class=size)
                    if bead not in b:
                        raise _session.EditError(f"No band could be derived for {bead}. {msg}")
                    e["band"] = {"lo": b[bead]["lo"], "hi": b[bead]["hi"]}
                else:
                    plate_band = s["bands"]["plate"].get(bead)
                    if not plate_band:
                        raise _session.EditError(f"The plate has no band for {bead} yet.")
                    ctx = self._context(state)
                    g = ctx["gating"].get(scope)
                    a = self._arrays(s, scope)
                    if not g or not a:
                        raise _session.EditError(f"Well {scope} has no gated events.")
                    k = ctx["class_index"][size]
                    inside = g["size"] == k
                    v = a["cls"][inside].astype(np.float64)
                    band, _msg = _gating.refit_band(np.log10(v[v > 0]), plate_band)
                    e["band"] = band
            elif t == "choose_population" and e.get("bead") == "all" and "beads" not in e:
                # "all" means the identities of this well whose beads split into two groups
                ctx = self._context(state)
                w = e.get("well")
                e["beads"] = [b["id"] for b in s["panel"]["beads"] if (ctx.get("signals", {}).get((w, b["id"])) or {}).get("split")]
                e.pop("bead")
            elif t == "resolve_item":
                # a decision is stored only for an item that exists now, bound to its present evidence
                an = self.compute(state)
                item = next((i for i in an["review"] if i["id"] == e.get("item")), None)
                if item is None and before is not None and before is not state:
                    item = next((i for i in self.compute(before)["review"] if i["id"] == e.get("item")), None)
                if item is None:
                    raise _session.EditError(f"There is no review item {e.get('item')!r} at present, so there is nothing to resolve.")
                e["evidence"] = item.get("evidence")
            return e

    def _gates_from_profiles(self, s: dict) -> tuple[dict, dict, str] | None:
        """Plate ovals for a new tightness or margin from the radial profiles stored with the automatic plate ovals,
        without deriving the plate structure again (the same ovals as `_auto`, in a fraction of the time). None when
        an oval has no stored profile."""
        classes = list(_panels.classes(s["panel"]))
        plate = s["gates"]["plate"]
        if not classes or any(not (plate.get(c) or {}).get("profile") or (plate.get(c) or {}).get("provenance") != "automatic"
                              for c in classes):
            return None
        g = s["gating"]
        profiles = [tuple(np.asarray(plate[c]["profile"][k], dtype=float) for k in ("center", "cov", "density", "d2")) for c in classes]
        gates, msgs = _gating.gates_from_profiles(profiles, [plate[c]["ref"] for c in classes], float(g["tightness"]), float(g["margin"]))
        out = {}
        for c, e in zip(classes, gates):
            if e is None:
                return None
            rec = copy.deepcopy(plate[c])
            rec.update(e.to_dict())
            rec.update({"tightness": float(g["tightness"]), "margin": float(g["margin"])})
            out[c] = rec
        return out, {}, " ".join(msgs)

    @staticmethod
    def _plate_view(s: dict) -> tuple[list[str], list, list, list, float]:
        """The plate's description of each size class for the joint search of a well's clusters: (classes, plate
        position and oval per class, plate bands per class, number of analytes per class, bead-like threshold)."""
        cls_ids = _panels.classes(s["panel"])
        classes = list(cls_ids)
        view, bands = [], []
        for c in classes:
            rec = s["gates"]["plate"].get(c)
            if not rec or rec.get("cx") is None:
                view.append(None)
            else:
                pe = _gating.Ellipse.from_dict(rec)
                view.append({"gate": pe, "ref": rec.get("ref") or [pe.cx, pe.cy], "cov": (rec.get("locator") or {}).get("cov")})
            bands.append([(float(v["lo"]), float(v["hi"])) for b in cls_ids[c] if (v := s["bands"]["plate"].get(b))])
        thr = max([float(r.get("bead_threshold", 0.0)) for r in s["gates"]["plate"].values()] or [0.0])
        return classes, view, bands, [len(cls_ids[c]) for c in classes], thr

    def _refit_wells(self, state: dict, wells: list[str], size: str, bands: bool = False) -> dict:
        """Ovals fitted to the own clusters of some wells, for every size class together ("ALL") or for one class.

        The clusters are assigned to the size classes jointly, keeping their order, the plate's distance between them and
        their relative widths. A fit that would break this, overlap another oval, or leave another class's oval on this
        class's beads is refused."""
        s = state["session"]
        classes, view, plate_bands, expected, thr = self._plate_view(s)
        sizes = classes if size == "ALL" else [size]
        for sz in sizes:
            if sz not in classes:
                raise _session.EditError(f"The panel has no size class {sz}.")
            if view[classes.index(sz)] is None and size != "ALL":
                raise _session.EditError(f"The plate has no oval for size class {sz} yet.")
        if all(v is None for v in view):
            raise _session.EditError("The plate has no ovals yet.")
        by_size: dict[str, dict] = {sz: {} for sz in sizes}
        band_wells: dict[str, dict] = {}
        notes = []
        ctx_r = None
        tight, marg = float(s["gating"]["tightness"]), float(s["gating"]["margin"])
        for w in wells:
            a = self._arrays(s, w)
            if not a or "fsc" not in a:
                raise _session.EditError(f"Well {w} has no events.")
            fit = _gating.fit_well_gates(a, thr, view, tight, marg, plate_bands, expected, classes)
            if fit["refuse"]:
                raise _session.EditError(f"Well {w}: {fit['refuse']}")
            if size == "ALL":
                for k, c in enumerate(classes):
                    if fit["ovals"][k] is not None:
                        by_size[c][w] = fit["ovals"][k].to_dict()
                if bands:
                    band_wells[w] = self._refit_well_bands(s, w, a, classes, fit)
            else:
                k = classes.index(size)
                if not fit["found"][k]:
                    raise _session.EditError(f"No cluster of size class {size} was found in well {w} at the plate's distance from the "
                                             "other size class. Fit both size classes together, or draw the oval by hand.")
                new = fit["ovals"][k]
                if ctx_r is None:
                    ctx_r = self._context(state)
                for j, c in enumerate(classes):
                    if c == size:
                        continue
                    g_ = ((ctx_r.get("gating") or {}).get(w) or {}).get("gates", {}).get(c)
                    if not g_ or g_.get("cx") is None:
                        continue
                    other = _gating.Ellipse.from_dict(g_)
                    pos = fit["positions"][k]
                    if other.contains(pos[0], pos[1]):
                        raise _session.EditError(f"In well {w} the oval of size class {c} holds the cluster that belongs to size class "
                                                 f"{size}. Fit both size classes together, or draw the ovals by hand.")
                    if _gating.overlaps(new, other):
                        raise _session.EditError(f"The oval fitted to the beads of size class {size} in well {w} would overlap the "
                                                 "oval of the other size class. Draw the oval by hand around the beads instead.")
                by_size[size][w] = new.to_dict()
                if bands:
                    only = dict(fit, ovals=[o if i == k else None for i, o in enumerate(fit["ovals"])])
                    band_wells[w] = {b: v for b, v in self._refit_well_bands(s, w, a, classes, only).items()
                                     if _panels.bead(s["panel"], b)["size"] == size}
            if fit["message"]:
                notes.append(f"Well {w}: {fit['message']}")
        out = {"message": " ".join(notes)}
        if size == "ALL":
            out["ellipses_by_size"] = by_size
            if band_wells:
                out["bands_by_well"] = band_wells
        else:
            out["ellipses"] = by_size[size]
            if band_wells:
                out["bands_by_well"] = band_wells
        return out

    def _refit_well_bands(self, s: dict, w: str, a: dict, classes: list[str], fit: dict) -> dict:
        """Bands of one well moved together with its new ovals: the plate bands (never bands already moved for this well,
        so that repeating the refit changes nothing), aligned by the shift and stretch of the classification signal,
        each then centred on the well's own peak among the events of its new oval. When the centred bands would break the
        order of the beads, the shifted bands are kept."""
        eff = _session.effective_bands(s, "plate")
        cls_ids = _panels.classes(s["panel"])
        # the shift of each size class from the well's own peaks inside its new oval (see gating.well_dye_shift); the
        # shift that places most events inside the bands is used where the peaks tell nothing
        offsets, scales = {}, {}
        for k, c in enumerate(classes):
            e = fit["ovals"][k]
            ids = [b for b in cls_ids.get(c, []) if b in eff]
            if e is None or not ids:
                continue
            v = a["cls"][e.contains(a["fsc"], a["ssc"])].astype(np.float64)
            chk = _gating.well_dye_shift(np.log10(v[v > 0]), {b: eff[b] for b in ids},
                                         {b: (s["bands"]["plate"].get(b) or {}).get("sd") for b in ids})
            if chk:
                offsets.update(chk["offsets"])
                scales.update(dict.fromkeys(ids, min(1., chk["stretch"])))
        shifted = {}
        for b, (lo, hi) in eff.items():
            center = .5 * math.log10(lo * hi) + offsets.get(b, fit["band_shift"] or 0.)
            hw = .5 * math.log10(hi / lo) * scales.get(b, 1.)
            shifted[b] = {"lo": 10 ** (center - hw), "hi": 10 ** (center + hw)}
        centred = dict(shifted)
        for k, c in enumerate(classes):
            e = fit["ovals"][k]
            if e is None:
                continue
            inside = e.contains(a["fsc"], a["ssc"])
            v = a["cls"][inside].astype(np.float64)
            lv = np.log10(v[v > 0])
            for b in cls_ids[c]:
                if b in shifted:
                    band, msg = _gating.refit_band(lv, shifted[b])
                    if not msg:
                        centred[b] = band
        trial = copy.deepcopy(s)
        trial["bands"]["wells"][w] = {b: dict(v, provenance="fitted") for b, v in centred.items()}
        try:
            _session.check_bands(trial)
            return {b: {"lo": float(v["lo"]), "hi": float(v["hi"])} for b, v in centred.items()}
        except _session.EditError:
            return {b: {"lo": float(v["lo"]), "hi": float(v["hi"])} for b, v in shifted.items()}

    def apply(self, state: dict, edits: list[dict], *, by: str = "", reason: str = "", source: str = "operator") -> dict:
        """Resolve and apply a list of edits as one step; if one fails, none is applied (EditError)."""
        st = state
        for e in edits:
            st = _session.apply(st, self.resolve(st, e, before=state), by=by, reason=reason, source=source)
            if e.get("type") in ("set_panel", "set_channels") and _panels.usable(st["session"].get("panel")) and self._ready_channels(st["session"]) \
                    and not st["session"]["gates"]["plate"]:
                try:
                    st = _session.apply(st, self.resolve(st, {"type": "auto_gate"}), by=by or "engine", source="engine",
                                        reason="Automatic gates derived for the new panel or channels.")
                except _session.EditError:
                    pass
        return st

    # ------------------------------------------------------------------------------------------
    # Stage 1: gating of every well
    # ------------------------------------------------------------------------------------------
    def _gate_wells(self, s: dict, ctx: dict) -> None:
        panel = s["panel"]
        classes = list(_panels.classes(panel))
        ctx["class_index"] = {c: i for i, c in enumerate(classes)}
        beads = panel["beads"]
        bead_index = {b["id"]: i for i, b in enumerate(beads)}
        ctx["bead_index"] = bead_index
        gs = s["gating"]
        plate = s["gates"]["plate"]
        wf = self._well_files(s)
        out = {}
        keys = []
        base = _h([self.provider.key(), {c: {k: v for k, v in r.items() if k != "profile"} for c, r in plate.items()},
                   s["bands"]["plate"], "v3", gs,
                   [(b["id"], b["size"]) for b in beads]])
        for w in _plate.sort_wells(wf):
            a = self.provider.arrays(wf[w]["file"])
            if not a or "fsc" not in a:
                continue
            wo = s["gates"]["wells"].get(w, {})
            wb = s["bands"]["wells"].get(w, {})
            key = _h([base, wf[w]["file"], wf[w].get("sha256"), wo, wb, (s["gates"].get("constants") or {}).get("pulse_ratio"), "joint2"])
            res = self._gatecache.get(key)
            if res is None:
                res = self._gate_one(w, a, s, classes, beads, bead_index)
                self._gatecache.put(key, res)
            out[w] = res
            keys.append(key)
        ctx["gating"] = out
        ctx["gate_keys"] = keys

    def _gate_one(self, w: str, a: dict, s: dict, classes: list[str], beads: list[dict], bead_index: dict) -> dict:
        gs = s["gating"]
        plate = s["gates"]["plate"]
        wo = s["gates"]["wells"].get(w, {})
        thr = max([float(r.get("bead_threshold", 0.0)) for r in plate.values()] or [0.0])
        bead_like = a["cls"] >= thr
        gates_out, ells = {}, []
        for c in classes:
            rec = plate.get(c)
            over = wo.get(c)
            if over:
                e = _gating.Ellipse.from_dict(over)
                fitted = over.get("provenance") == "fitted"
                gates_out[c] = dict(e.to_dict(), placement="fitted" if fitted else "operator", how=over.get("provenance", "operator"),
                                    shift=None, displaced=None)
                ells.append(e)
                continue
            if not rec:
                gates_out[c] = {"cx": None, "cy": None, "rx": None, "ry": None, "angle": None, "placement": "none", "shift": None, "displaced": None}
                ells.append(None)
                continue
            e = _gating.Ellipse.from_dict(rec)
            ref = np.asarray(rec.get("ref") or [e.cx, e.cy], dtype=float)
            loc = rec.get("locator")
            if loc is None:
                m_ = e.matrix() / 3.5
                loc = {"cov": m_.tolist(), "d2": _gating.LOCATOR_D2}
            cov = np.asarray(loc["cov"], dtype=float)
            mkey = _h([self.provider.key(), w, self._well_files(s)[w]["file"], self._well_files(s)[w].get("sha256"), loc, thr, ref.tolist()])
            med = self._medians.get(mkey)
            if med is None:
                m, n_sel, settled = _gating.cluster_median(loc, a["fsc"], a["ssc"], bead_like, ref)
                med = (None if m is None else m.tolist(), n_sel, settled)
                self._medians.put(mkey, med)
            m, n_sel, settled = med
            off = np.array([e.cx, e.cy]) - ref
            shift = None if m is None else ((np.asarray(m) - ref) / np.abs(ref)).tolist()
            if m is not None and gs.get("follow", True) and _gating.shift_ok(m, ref, cov, float(gs["max_shift"]), float(gs["max_shift_sd"])):
                ew = e.moved_to(m[0] + off[0], m[1] + off[1])
                gates_out[c] = dict(ew.to_dict(), placement="cluster", shift=shift, displaced=None, settled=settled)
            else:
                ew = e
                disp = None if m is None else [m[0] + off[0], m[1] + off[1]]
                gates_out[c] = dict(e.to_dict(), placement="plate", shift=shift, displaced=disp, settled=settled,
                                    located=m is not None, followed=bool(gs.get("follow", True)))
            ells.append(ew)
        bands_eff = {}
        band_src = {}
        for b in beads:
            v = s["bands"]["wells"].get(w, {}).get(b["id"]) or s["bands"]["plate"].get(b["id"])
            if v:
                bands_eff[b["id"]] = (float(v["lo"]), float(v["hi"]))
                band_src[b["id"]] = "well" if b["id"] in s["bands"]["wells"].get(w, {}) else "plate"
        band_list = [(bead_index[b], classes.index(_panels.bead(s["panel"], b)["size"]), lo, hi) for b, (lo, hi) in bands_eff.items()]
        cls_ids = _panels.classes(s["panel"])
        class_bands = [[bands_eff[b] for b in cls_ids[c] if b in bands_eff] for c in classes]
        # the robust covariance of each class's cluster and the pulse shape of single beads, for the share the ovals hold
        covs = [((plate.get(c) or {}).get("locator") or {}).get("cov") for c in classes]
        pulse = (s["gates"].get("constants") or {}).get("pulse_ratio") or {}
        hkey = "cls_h" if "cls_h" in a else ("fsc_h" if "fsc_h" in a else None)
        ratio = None
        if hkey and pulse:
            num = a["cls"] if hkey == "cls_h" else a["fsc"]
            hh = a[hkey].astype(np.float64)
            with np.errstate(divide="ignore", invalid="ignore"):
                ratio = np.where(hh > 0, num.astype(np.float64) / hh, np.inf)
        singles = [None if ratio is None or str(k) not in pulse else ratio <= 1.5 * float(pulse[str(k)]) for k in range(len(classes))]

        def place(ovals):
            sz, bd, ov = _gating.assign(a["fsc"], a["ssc"], a["cls"], ovals, band_list)
            for k, c in enumerate(classes):
                gates_out[c]["n"] = int((sz == k).sum())
                gates_out[c]["outside"] = _gating.outside_beads(a["fsc"], a["ssc"], a["cls"], sz, k, class_bands[k], ovals[k],
                                                                cov=covs[k], single=singles[k])
            return sz, bd, ov

        size, bead, overlap = place(ells)
        # overlap of the ovals as drawn, judged on their outlines
        geo = [[classes[i], classes[j]] for i in range(len(ells)) for j in range(i + 1, len(ells))
               if ells[i] is not None and ells[j] is not None and _gating.overlaps(ells[i], ells[j])]
        joint = None
        if self._suspicious(a, s, classes, gates_out, ells, bead_like, size, bead):
            joint, withheld = self._joint_check(w, a, s, classes, class_bands, gates_out, ells, bead_like, thr)
            if withheld:
                ells = [None if k in withheld else e for k, e in enumerate(ells)]
                size, bead, overlap_w = place(ells)
                overlap = max(overlap, overlap_w)
        own = bool(s["gates"]["wells"].get(w)) or bool(s["bands"]["wells"].get(w))
        # Keep all neighbours in the reference, including a peak whose own band was edited.
        dye = {}
        reference = _session.effective_bands(s, "plate")
        # Use the same acquisition interval for every size class, including gaps between events.
        time = a.get("t")
        duration = np.ptp(time) if time is not None and len(time) else 0.
        elapsed = (time.astype(float) - time.min()) / duration if duration > 0 else None
        for k, c in enumerate(classes):
            ids = [b for b in cls_ids[c] if b in bands_eff]
            if not ids:
                continue
            ev = (size == k) & bead_like
            if gs.get("singlets") and singles[k] is not None:
                ev &= singles[k]
            lv = np.log10(a["cls"][ev].astype(np.float64).clip(1e-300))
            # Plate edits change the edges, not the identities of the pooled peaks.
            info = plate.get(c, {}).get("bands_info") or {}
            profile = info.get("reference")
            if profile and all(b in profile for b in ids):
                reference.update({b: profile[b][:2] for b in ids})
            else:
                profile = None
                for b, center in (info.get("assignment") or {}).items():
                    if center is not None:
                        reference[b] = (10 ** center, 10 ** center)
            chk = _gating.well_dye_shift(lv, {b: reference.get(b, bands_eff[b]) for b in ids},
                                         {b: (s["bands"]["plate"].get(b) or {}).get("sd") for b in ids},
                                         effective=bands_eff, reference=profile,
                                         elapsed=elapsed[ev] if elapsed is not None else None,
                                         reporter=a["rep"][ev] if "rep" in a else None,
                                         foreign_limit=gs.get("identity_foreign", _gating.DYE_FOREIGN),
                                         median_limit=gs.get("identity_median", _gating.DYE_MEDIAN))
            if chk:
                dye[c] = chk
        if own:
            # Reconstruct the plate gate on the very same events. An oval
            # can remove the evidence for a problem as well as the problem.
            baseline = dict(s, gates=dict(s["gates"], wells={}), bands=dict(s["bands"], wells={}))
            original = self._gate_one(w, a, baseline, classes, beads, bead_index)
            for k, c in enumerate(classes):
                prior = original["dye"].get(c)
                if not prior:
                    continue
                chk = dye.setdefault(c, copy.deepcopy(prior))
                _gating.check_capture(chk, prior, k, original, bead, bead_index, a, bands_eff)
        return {"gates": gates_out, "own_gate": own, "bands": bands_eff, "band_source": band_src, "size": size, "bead": bead,
                "dye": dye,
                "n_events": int(len(a["fsc"])), "n_bead_like": int(bead_like.sum()), "n_in_gates": int((size >= 0).sum()),
                "overlap": overlap, "overlap_ovals": geo, "threshold": thr, "joint": joint,
                "file_hash": (self._well_files(s).get(w) or {}).get("sha256")}

    @staticmethod
    def _suspicious(a, s, classes, gates_out, ells, bead_like, size, bead) -> bool:
        """Whether a well's placement needs the joint search of its clusters: an automatic oval that did not follow its
        cluster, two followed ovals that no longer keep the plate's distance, many beads of a class outside the ovals, or
        bead-like events inside an oval that mostly miss the identity bands."""
        plate = s["gates"]["plate"]
        logs = {}
        for k, c in enumerate(classes):
            go = gates_out[c]
            if go["placement"] == "plate":
                return True
            ob = go.get("outside") or {}
            if ob.get("share", 0) >= 0.35 and ob.get("n", 0) >= 30 and ob.get("where") and \
                    not any(e is not None and e.scaled(2.0).contains(*ob["where"]) for e in ells):
                # the class's beads outside the ovals lie, by their median, away from every oval: one or several groups
                # elsewhere (a tighter oval alone leaves its tails outside, around the oval)
                return True
            if ells[k] is not None:
                n_in = int((bead_like & (size == k)).sum())
                if n_in >= 100 and int(((size == k) & (bead >= 0)).sum()) < 0.5 * n_in:
                    return True
            rec = plate.get(c)
            if go["placement"] == "cluster" and rec and rec.get("ref"):
                # the followed cluster median, as a shift from the plate position in decades
                ref = rec["ref"]
                m = (go["cx"] - (rec["cx"] - ref[0]), go["cy"] - (rec["cy"] - ref[1]))
                if m[0] > 0 and m[1] > 0:
                    logs[k] = (math.log10(m[0]) - math.log10(ref[0]), math.log10(m[1]) - math.log10(ref[1]))
        ks = sorted(logs)
        for i in ks:
            for j in ks:
                if i < j and (abs(logs[i][0] - logs[j][0]) > _gating.VECTOR_TOL or abs(logs[i][1] - logs[j][1]) > _gating.VECTOR_TOL):
                    return True
        return False

    def _joint_check(self, w, a, s, classes, class_bands, gates_out, ells, bead_like, thr) -> tuple[dict, set]:
        """The clusters of a suspicious well, assigned to the size classes jointly (see gating.joint_assign).

        An automatic oval whose events are mostly a cluster that the joint view gives to another size class is withheld
        (it reports no beads, so the class has no signal rather than the other class's); an oval drawn or fitted by the
        operator is only marked. Returns (summary for the review, indices of withheld classes)."""
        _cl, view, _b, expected, _t = self._plate_view(s)
        jc = _gating.well_clusters(a, thr, view, class_bands, expected)
        peaks = jc["peaks"]
        withheld = set()
        holds = {}
        if jc["n_found"] >= 2 and not jc["conflict"]:
            owner = {p: k for k, p in enumerate(jc["assign"]) if p is not None}
            for k, c in enumerate(classes):
                if ells[k] is None:
                    continue
                inside = ells[k].contains(a["fsc"], a["ssc"]) & bead_like
                n_in = int(inside.sum())
                if n_in < 30 or not peaks:
                    continue
                cnt = [int(inside[p["idx"]].sum()) for p in peaks]
                p = int(np.argmax(cnt))
                j = owner.get(p)
                if cnt[p] >= 30 and cnt[p] >= 0.5 * n_in and j is not None and j != k:
                    holds[c] = classes[j]
                    gates_out[c]["holds"] = classes[j]
                    if gates_out[c]["placement"] in ("cluster", "plate"):
                        withheld.add(k)
                        gates_out[c]["withheld"] = True
        cs = jc["class_shift"]
        shifted = cs["inside"] is not None and abs(cs["shift"]) >= 0.02 and cs["inside"] - (cs["inside_plate"] or 0) >= 0.15
        mv = jc["moved"]
        summary = {"positions": {classes[k]: pos for k, pos in enumerate(jc["positions"]) if pos is not None},
                   "n": {classes[k]: peaks[p]["n"] for k, p in enumerate(jc["assign"]) if p is not None},
                   "found": jc["n_found"], "conflict": jc["conflict"], "ambiguous": jc["ambiguous"], "holds": holds,
                   "class_shift_pct": (100.0 * (10 ** cs["shift"] - 1)) if shifted else None,
                   "inside_plate_bands": cs["inside_plate"], "inside_shifted_bands": cs["inside"] if shifted else None,
                   "moved": None if not mv else {"share_here": mv["share_here"], "here": dict(zip(classes, mv["here"])),
                                                 "other": dict(zip(classes, mv["other"])), "in_time": mv["in_time"],
                                                 "earlier": mv["earlier"]}}
        return summary, withheld

    def _well_stats(self, a: dict, g: dict, n_classes: int) -> dict:
        """Statistics of one well used for plate-wide constants of the signal stage."""
        if "stats" in g:
            return g["stats"]
        bead, size = g["bead"], g["size"]
        classes = range(n_classes)
        sel = bead >= 0
        rv = a["rep"][sel].astype(np.float64)
        neg = rv[rv < 0]
        stats = {"n": int(len(rv)), "neg_n": int(len(neg)), "neg_ss": float(np.sum(neg ** 2)), "pmed": [], "psd": [], "ratio": {}}
        if len(rv):
            lab = bead[sel]
            order = np.argsort(lab, kind="stable")
            lab_s, rv_s = lab[order], rv[order]
            for grp in np.split(rv_s, np.flatnonzero(np.diff(lab_s)) + 1):
                if len(grp) >= 50:
                    md = float(np.median(grp))
                    stats["pmed"].append(md)
                    stats["psd"].append(1.4826 * float(np.median(np.abs(grp - md))))
        hkey = "cls_h" if "cls_h" in a else ("fsc_h" if "fsc_h" in a else None)
        if hkey:
            num = a["cls"] if hkey == "cls_h" else a["fsc"]
            for k in classes:
                m = size == k
                if m.sum() >= 20:
                    hh = a[hkey][m].astype(np.float64)
                    r = num[m].astype(np.float64) / np.where(hh > 0, hh, np.nan)
                    r = r[np.isfinite(r)]
                    if len(r):
                        stats["ratio"][k] = float(np.median(r))
        g["stats"] = stats
        return stats

    # ------------------------------------------------------------------------------------------
    # Stage 2: signals
    # ------------------------------------------------------------------------------------------
    def _signals(self, s: dict, ctx: dict) -> None:
        beads = s["panel"]["beads"]
        sig = s["signal"]
        wf = self._well_files(s)
        # plate-wide constants: noise cofactor of the reporter scale, pulse shape of single beads
        stored = s["gates"].get("constants")
        if stored:
            w_st = float(stored["reporter_cofactor"])
            const = (w_st, {int(k): float(v) for k, v in stored.get("pulse_ratio", {}).items()},
                     float(stored.get("noise_sd", w_st / 2.0) or 0.0))
        else:
            ckey = _h([ctx["gate_keys"], sorted((w, (e or {}).get("type"), (e or {}).get("level")) for w, e in s["wells"].items())])
            const = self._consts.get(ckey)
            if const is None:
                const = self._plate_constants(s, ctx, wf)
                self._consts.put(ckey, const)
        w_cof, ratio_ref, noise = const
        # the noise is never taken larger than the spread of the blank wells as the plate map now describes them
        cap = self._blank_spread(s, ctx, wf)
        if cap is not None:
            noise = min(noise, cap) if noise > 0 else cap
        ctx["cofactor"] = w_cof
        ctx["noise_sd"] = float(f"{noise:.2g}") if noise > 0 else 0.0
        top = float(getattr(self.provider, "ranges", {}).get("rep", 0.0) or 0.0)
        rows = {}
        self._signal_rows(s, ctx, wf, sig, w_cof, ratio_ref, top, rows)

    def _plate_constants(self, s: dict, ctx: dict, wf: dict) -> tuple[float, dict, float]:
        """Noise of the reporter detector, the cofactor of the reporter scale and the pulse shape of single beads, from
        the wells that follow the plate gates (rounded, so that small changes do not ripple through every well).

        The noise is the spread of the events near zero: the root mean square of the negative reporter values, which only
        detector noise produces. It is never taken larger than the spread of the beads of the blank wells (blanks and
        standards at level 0), and when no negative values are recorded (an instrument that stores no values below
        zero) that spread is the estimate. The cofactor is twice the noise, at least 1."""
        neg_n = neg_ss = tot = 0
        ratios = {}
        n_classes = len(ctx.get("class_index", {})) or 2
        for w, g in ctx["gating"].items():
            if g.get("own_gate"):
                continue
            st = self._well_stats(self.provider.arrays(wf[w]["file"]), g, n_classes)
            neg_n += st["neg_n"]
            neg_ss += st["neg_ss"]
            tot += st["n"]
            for k, r in st["ratio"].items():
                ratios.setdefault(k, []).append(r)
        sig_neg = math.sqrt(neg_ss / neg_n) if neg_n >= max(20, 0.001 * tot) else None
        sig_blank = self._blank_spread(s, ctx, wf)
        if sig_neg is not None:
            noise = min(sig_neg, sig_blank) if sig_blank is not None else sig_neg
        else:
            noise = sig_blank or 0.0
        noise = float(f"{noise:.2g}") if noise > 0 else 0.0
        w_cof = float(f"{max(2.0 * noise, 1.0):.2g}")
        ratio_ref = {k: float(f"{np.median(v):.3g}") for k, v in ratios.items()}
        return w_cof, ratio_ref, noise

    def _blank_spread(self, s: dict, ctx: dict, wf: dict) -> float | None:
        """Median robust standard deviation of the reporter values of the bead populations of the blank wells (blanks and
        standards at level 0), or None when the plate map names no blank well with enough beads."""
        n_classes = len(ctx.get("class_index", {})) or 2
        sds = []
        for w, e in s["wells"].items():
            if not e or not (e.get("type") == "blank" or (e.get("type") == "standard" and e.get("level") == 0)):
                continue
            g = ctx["gating"].get(w)
            if g is None or w not in wf:
                continue
            sds.extend(self._well_stats(self.provider.arrays(wf[w]["file"]), g, n_classes)["psd"])
        return float(np.median(sds)) if sds else None

    def _signal_rows(self, s, ctx, wf, sig, w_cof, ratio_ref, top, rows) -> None:
        beads = s["panel"]["beads"]
        base = _h([self.provider.key(), sig, round(w_cof, 6), ctx.get("noise_sd"), ratio_ref, bool(s["gating"].get("singlets")), top,
                   [b["id"] for b in beads]])
        for (w, g), gkey in zip(ctx["gating"].items(), ctx["gate_keys"]):
            a = self.provider.arrays(wf[w]["file"])
            pops = s["populations"].get(w, {})
            key = _h([base, gkey, pops])
            top_w = float((getattr(self.provider, "file_ranges", {}) or {}).get(wf[w]["file"], {}).get("rep", 0.0) or top)
            key = _h([key, top_w])
            res = self._sigcache.get(key)
            if res is None:
                res = self._signal_one(w, a, g, beads, ctx["bead_index"], sig, pops, w_cof, top_w, ratio_ref, bool(s["gating"].get("singlets")), s,
                                       noise=ctx.get("noise_sd"))
                self._sigcache.put(key, res)
            for b, r in res.items():
                rows[(w, b)] = dict(r)
        # shift of the classification level against the plate
        for b in beads:
            meds = [r["class_median"] for (w, bb), r in rows.items() if bb == b["id"] and r.get("class_median") and
                    ctx["gating"][w]["band_source"].get(b["id"]) == "plate"]
            pm = float(np.median(meds)) if meds else None
            for (w, bb), r in rows.items():
                if bb == b["id"]:
                    r["class_shift_pct"] = 100.0 * (r["class_median"] / pm - 1.0) if (pm and r.get("class_median")) else None
        ctx["signals"] = rows

    def _signal_one(self, w, a, g, beads, bead_index, sig, pops, w_cof, top, ratio_ref, singlets, s, noise=None) -> dict:
        out = {}
        hkey = "cls_h" if "cls_h" in a else ("fsc_h" if "fsc_h" in a else None)
        classes = list(_panels.classes(s["panel"]))
        # one stable sort by bead label keeps every bead's events in the order of acquisition
        order = np.argsort(g["bead"], kind="stable")
        lab = g["bead"][order]
        starts = np.searchsorted(lab, np.arange(len(beads) + 1))
        rep_s = a["rep"][order]
        cls_s = a["cls"][order]
        num_s = (a["cls"] if hkey == "cls_h" else a["fsc"])[order] if hkey else None
        hh_s = a[hkey][order] if hkey else None
        for b in beads:
            i = bead_index[b["id"]]
            sl = slice(starts[i], starts[i + 1])
            v = rep_s[sl].astype(np.float64)
            agg_share = None
            if hkey and len(v):
                k = classes.index(b["size"])
                ref = ratio_ref.get(k)
                if ref:
                    hh = hh_s[sl].astype(np.float64)
                    r = num_s[sl].astype(np.float64) / np.where(hh > 0, hh, np.nan)
                    agg = r > 1.5 * ref
                    agg_share = float(agg.mean())
                    if singlets:
                        v = v[~agg]
            # events are stored in the order of acquisition
            r = _signals.summarize(v, None, sig, w_cof, top, choice=pops.get(b["id"], "main"), seed=1000 * i + bead_index[b["id"]],
                                   noise=noise)
            r["aggregates"] = agg_share
            cl = cls_s[sl].astype(np.float64)
            r["class_median"] = _signals.median(cl) if len(cl) else None
            out[b["id"]] = r
        return out

    # ------------------------------------------------------------------------------------------
    # Stage 3: curves
    # ------------------------------------------------------------------------------------------
    def _curve_settings(self, s: dict, key: str) -> dict:
        st = dict(_session.DEFAULT_CURVES["all"])
        st.update(s["curves"].get("all", {}))
        st.update(s["curves"].get(key.split("@")[0], {}))
        st.update(s["curves"].get(key, {}))
        return st

    def _curves(self, s: dict, ctx: dict) -> None:
        panel = s["panel"]
        wells = s["wells"]
        min_beads = int(s["signal"]["min_beads"])
        sets = sorted({e.get("set", "1") for e in wells.values() if e.get("type") in ("standard", "blank")}) or ["1"]
        ctx["sets"] = sets
        withheld = self.dye_withheld(s, ctx)
        problems, meta = [], []
        cur = {}
        for set_ in sets:
            for b in panel["beads"]:
                key = curve_key(b["id"], set_)
                st = self._curve_settings(s, key)
                pts = []
                for w in _plate.sort_wells(wells):
                    e = wells[w]
                    if e.get("type") not in ("standard", "blank") or e.get("set", "1") != set_:
                        continue
                    lv = int(e.get("level") or 0)
                    if e["type"] == "blank":
                        lv = 0
                    nom = _panels.nominal(panel, b["id"], lv)
                    r = ctx["signals"].get((w, b["id"]))
                    ex = s["exclusions"].get(w, {})
                    excluded = ex.get("all") or ex.get(b["id"])
                    reason, usable = "", True
                    if r is None:
                        usable, reason = False, "no events for this well"
                    elif r["n_used"] < min_beads:
                        usable, reason = False, f"not reportable: {r['n_used']} beads"
                    elif r["signal"] is None or r["signal"] <= 0:
                        usable, reason = False, "the signal is not positive"
                    elif not np.isfinite(nom):
                        usable, reason = False, "no nominal concentration"
                    elif b["id"] in withheld.get(w, []):
                        usable = False
                        reason = ("identity uncertain: neighbouring beads may mix in this well"
                                  if withheld[w][b["id"]] == "identity uncertain" else "check capture after changing the gate")
                    used = usable and not excluded and (lv > 0 or st.get("blank", True))
                    if usable and excluded:
                        reason = "left out by the operator" + (f": {excluded.get('reason')}" if excluded.get("reason") else "")
                    elif usable and lv == 0 and not st.get("blank", True):
                        reason = "the blank is not used as an anchor of the fit"
                    pts.append({"well": w, "level": lv, "nominal": nom, "signal": None if r is None else r["signal"],
                                "used": bool(used), "usable": bool(usable), "excluded": bool(excluded), "reason": reason})
                cur[key] = {"bead": b["id"], "set": set_, "settings": st, "points": pts}
                if _panels.bead(panel, b["id"]).get("top") is None and not _panels.bead(panel, b["id"]).get("concentrations"):
                    cur[key]["no_top"] = True
                    continue
                used = [p for p in pts if p["used"]]
                n_levels = len({p["level"] for p in used if p["level"] > 0})
                cur[key]["n_levels"] = n_levels
                if n_levels < 4 or len(used) < 5:
                    continue
                x = np.array([p["nominal"] for p in used], dtype=float)
                y = np.array([p["signal"] for p in used], dtype=float)
                extra = [p for p in pts if p["usable"] and not p["used"] and np.isfinite(p["nominal"])]
                pb = {"x": x, "y": y, "x_extra": np.array([p["nominal"] for p in extra], dtype=float),
                      "y_extra": np.array([p["signal"] for p in extra], dtype=float), "model": st["model"], "weighting": st["weighting"],
                      "n_levels": n_levels, "seed": 1 + sum(ord(ch) for ch in key), "n_boot": self.n_boot}
                fkey = _h([x.round(12).tolist(), y.tolist(), pb["x_extra"].tolist(), pb["y_extra"].tolist(), st["model"], st["weighting"],
                           n_levels, pb["seed"], self.n_boot])
                cur[key]["fkey"] = fkey
                cur[key]["extra"] = extra
                if self._fits.get(fkey) is None:
                    if self._mode == "auto" and self._fits.get(fkey + ":quick") is not None:
                        cur[key]["fkey"] = fkey + ":quick"
                        ctx["intervals_pending"] = True
                    else:
                        problems.append(pb)
                        meta.append(fkey)
                # the fit with every usable point (shown faintly when points are left out)
                if any(p["excluded"] and p["usable"] for p in pts):
                    allp = [p for p in pts if p["usable"] and (p["level"] > 0 or st.get("blank", True))]
                    xa = np.array([p["nominal"] for p in allp], dtype=float)
                    ya = np.array([p["signal"] for p in allp], dtype=float)
                    nla = len({p["level"] for p in allp if p["level"] > 0})
                    akey = _h(["all", xa.tolist(), ya.tolist(), st["model"], st["weighting"]])
                    cur[key]["akey"] = akey
                    if self._fits.get(akey) is None:
                        problems.append({"x": xa, "y": ya, "x_extra": np.empty(0), "y_extra": np.empty(0), "model": st["model"],
                                         "weighting": st["weighting"], "n_levels": nla, "seed": 7, "n_boot": 0})
                        meta.append(akey)
        if problems:
            boots = [p.pop("n_boot") for p in problems]
            # problems with and without resampling are solved in two calls
            idx_b = [i for i, nb in enumerate(boots) if nb > 0]
            idx_0 = [i for i, nb in enumerate(boots) if nb == 0]
            if self._mode == "auto" and len(idx_b) > 2:
                # many curves change at once: the point estimates come first, the intervals in a second step
                for i in idx_b:
                    quick = meta[i] + ":quick"
                    for key_, c_ in cur.items():
                        if c_.get("fkey") == meta[i]:
                            c_["fkey"] = quick
                    meta[i] = quick
                ctx["intervals_pending"] = True
                idx_0 = sorted(idx_0 + idx_b)
                idx_b = []
            for idx, nb in ((idx_b, self.n_boot), (idx_0, 0)):
                if not idx:
                    continue
                try:
                    res = _curves.fit_problems([problems[i] for i in idx], n_boot=nb)
                except Exception as exc:  # a numerical failure must not stop the analysis
                    if self.strict:
                        raise
                    log.exception("curve fitting failed")
                    res = [{"error": str(exc)} for _ in idx]
                for i, r in zip(idx, res):
                    self._fits.put(meta[i], r)
        ctx["curve_raw"] = cur

    # ------------------------------------------------------------------------------------------
    # Stage 4: limits, quantities
    # ------------------------------------------------------------------------------------------
    def _replicate_groups(self, s: dict, ctx: dict, bead: str, set_: str | None = None) -> list[tuple[list[str], np.ndarray]]:
        """Groups of replicate wells of one analyte (of one calibration set, when given), in plate order."""
        min_beads = int(s["signal"]["min_beads"])
        groups: dict[tuple, list[str]] = {}
        withheld = self.dye_withheld(s, ctx)
        for w in _plate.sort_wells(s["wells"]):
            e = s["wells"][w]
            if e.get("type") in (None, "empty"):
                continue
            if set_ is not None and e.get("set", "1") != set_:
                continue
            ex = s["exclusions"].get(w, {})
            if ex.get("all") or ex.get(bead) or bead in withheld.get(w, ()):
                continue
            r = ctx["signals"].get((w, bead))
            if r is None or r["n_used"] < min_beads or not r["signal"] or r["signal"] <= 0:
                continue
            groups.setdefault(_plate.content_key(e, w), []).append(w)
        out = []
        for k, ws in groups.items():
            if len(ws) >= 2:
                out.append((ws, np.log10([ctx["signals"][(w, bead)]["signal"] for w in ws])))
        return out

    def _finish_curves(self, s: dict, ctx: dict) -> None:
        lim = s["limits"]
        out = {}
        for key, c in ctx["curve_raw"].items():
            groups = self._replicate_groups(s, ctx, c["bead"], c["set"])
            fkey = _h([key, c.get("fkey"), c.get("akey"), c.get("no_top"), c.get("n_levels"), c["points"], lim, c.get("settings"),
                       [(ws, np.round(v, 5).tolist()) for ws, v in groups], _panels.bead(s["panel"], c["bead"]), s["panel"]["standards"]])
            hit = self._finished.get(fkey)
            if hit is not None:
                out[key] = (copy.deepcopy(hit[0]), dict(hit[1]))
                continue
            out[key] = self._finish_one(s, ctx, key, c, groups, lim)
            self._finished.put(fkey, (copy.deepcopy(out[key][0]), dict(out[key][1])))
        ctx["curves"] = out

    def _finish_one(self, s: dict, ctx: dict, key: str, c: dict, groups: list, lim: dict) -> tuple[dict, dict]:
        if True:
            obj = {"bead": c["bead"], "set": c["set"], "model": None, "reason": "", "objective": _curves.OBJECTIVES[c["settings"]["weighting"]],
                   "weighting": c["settings"]["weighting"], "params": None, "points": [], "grid": None,
                   "limits": {"blank_signal": None, "lob_signal": None, "lod_signal": None, "lod": None, "lloq": None, "uloq": None},
                   "levels": [], "models": None, "with_all_points": None, "quality": "none", "message": "",
                   "bootstrap": None, "variability": None}
            internal = {"ok": False, "p": None, "boots": np.empty((0, 5))}
            fit = self._fits.get(c.get("fkey")) if c.get("fkey") else None
            panel_bead = _panels.bead(s["panel"], c["bead"])
            analyte = panel_bead["analyte"]
            for p in c["points"]:
                obj["points"].append({"well": p["well"], "level": p["level"], "nominal": p["nominal"], "signal": p["signal"],
                                      "used": p["used"], "fitted": None, "back": None, "recovery": None, "residual": None,
                                      "influence_pct": None, "reason": p["reason"], "pending": False})
            if _panels.needs_series(s["panel"]):
                obj["message"] = "Complete the standard series in Panel before fitting curves."
                return obj, internal
            if c.get("no_top"):
                obj["message"] = (f"The concentration of the top standard of {analyte} is not known. Enter it from the certificate "
                                  "of the kit lot; until then no concentration can be read for this analyte.")
                return obj, internal
            if fit is None or "error" in fit:
                n_lv = c.get("n_levels", 0)
                n_w = sum(1 for p_ in c["points"] if p_.get("used"))
                if fit is not None:
                    obj["message"] = f"The curve of {analyte} could not be fitted ({fit['error']})."
                elif n_lv < 4:
                    obj["message"] = (f"Only {n_lv} standard level{'s' if n_lv != 1 else ''} of {analyte} "
                                      f"{'have' if n_lv != 1 else 'has'} a usable well; a curve needs at least four levels.")
                else:
                    obj["message"] = (f"The standards of {analyte} give {n_w} usable well{'s' if n_w != 1 else ''} on {n_lv} levels; a curve of "
                                      "four parameters needs at least five wells (for example the blank or a replicate in addition).")
                return obj, internal
            p = fit["fit"]["params"]
            internal.update({"ok": True, "p": p, "boots": fit["boots"], "fit": fit})
            obj["model"] = fit["model"]
            obj["reason"] = fit["reason"]
            obj["params"] = {"a": p[0], "d": p[1], "c": p[2], "b": p[3], "g": p[4]}
            obj["models"] = {"4PL": fit["models"]["4PL"], "5PL": fit["models"]["5PL"], "p": fit["models"]["p"]}
            obj["bootstrap"] = {"n": int(len(fit["boots"])), "failed": int(fit["boot_failed"])}
            # points: fitted, back-calculated, recovery, residual
            used_pts = [q for q in obj["points"] if q["used"]]
            for q in obj["points"]:
                if q["signal"] is None or not np.isfinite(q["nominal"]):
                    continue
                q["fitted"] = float(_curves.curve(np.array([q["nominal"]]), p)[0])
                if q["signal"] and q["signal"] > 0:
                    back = float(_curves.inverse(np.array([q["signal"]]), p)[0])
                    # a signal at or below the fitted blank has no concentration: no zero, no 0% recovery
                    q["back"] = back if (np.isfinite(back) and back > 0) else None
                    q["below_blank"] = bool(q["signal"] <= p[0])
                    if q["nominal"] > 0 and q["back"] is not None:
                        q["recovery"] = _curves.whole_percent(100.0 * q["back"] / q["nominal"])
                    q["residual"] = float(math.log10(q["signal"]) - math.log10(q["fitted"])) if q["fitted"] > 0 else None
            # variability between wells
            s_all, n_all = _curves.replicate_sd([g[1] for g in groups])
            low = [g[1] for g in groups if 10 ** np.mean(g[1]) < 3.0 * p[0]]
            s_low, n_low = _curves.replicate_sd(low)
            basis = f"{n_all} groups of replicate wells"
            if n_low < 3:
                s_low = s_all
            resid_sd = float(np.sqrt(np.sum(np.asarray(fit["residuals"]) ** 2) / max(fit["fit"]["n"] - fit["fit"]["k"], 1))) \
                if fit["mode"] == "relative" else float(np.std([math.log10(q["signal"] / q["fitted"]) for q in used_pts if q["fitted"]], ddof=1))
            fallback = False
            if not np.isfinite(s_all):
                s_all = s_low = resid_sd
                fallback = True
                basis = "no replicate wells: the residual standard deviation of the fit is used instead"
            obj["variability"] = {"sd_log10": s_all, "sd_low_log10": s_low, "groups": n_all, "basis": basis, "residual_sd_log10": resid_sd}
            # blank measurements are the blank wells of the set, whether or not the blank anchors the fit
            blanks = np.array([q["signal"] for q in c["points"] if q["level"] == 0 and q.get("usable") and not q.get("excluded")
                               and q["signal"]], dtype=float)
            L = _curves.limits(p, s_low, lim.get("method", "replicates"), float(lim.get("k", 3)), blanks)
            if lim.get("method") == "blank_sd" and len(blanks) < 2:
                L["basis"] += (f" (the setting asks for the blank wells, but only {len(blanks)} usable blank well"
                               f"{'s are' if len(blanks) != 1 else ' is'} available)")
            # levels and quantifiable range on the complete expected series
            levels_expected = list(range(1, int(s["panel"]["standards"]["levels"])))
            nominal = {lv: _panels.nominal(s["panel"], c["bead"], lv) for lv in levels_expected}
            recov = {}
            for q in used_pts:
                if q["level"] > 0 and q["recovery"] is not None:
                    recov.setdefault(q["level"], []).append(q["recovery"])
            levels = _curves.level_table(levels_expected, nominal, recov, p, s_all, lim["recovery"], lim.get("recovery_ends", lim["recovery"]), float(lim["max_cv"]))
            # levels below the limit of detection cannot start the quantifiable range: applied before the range is chosen
            below_lod = [lv["level"] for lv in levels if L["lod"] is not None and lv["nominal"] < L["lod"]]
            for lv in levels:
                if lv["level"] in below_lod:
                    lv["passes"] = lv["passes_as_end"] = False
                    lv["below_lod"] = True
            rng_, notes = _curves.quantifiable_range(levels, int(lim.get("min_levels", 2)))
            lloq = rng_["lo"]["nominal"] if rng_ else None
            uloq = rng_["hi"]["nominal"] if rng_ else None
            if below_lod and rng_ and any(lv < rng_["lo"]["level"] for lv in below_lod):
                notes.append("Level" + ("s " if len(below_lod) > 1 else " ") + ", ".join(f"C{x}" for x in below_lod)
                             + " lie" + ("" if len(below_lod) > 1 else "s") + " below the limit of detection and cannot start the quantifiable range.")
            internal["range_levels"] = (rng_["lo"]["level"], rng_["hi"]["level"]) if rng_ else None
            obj["levels"] = [{k: v for k, v in lv.items() if k != "loglog_slope"} for lv in levels]
            obj["criteria"] = {"max_cv": float(lim["max_cv"]), "recovery": list(lim["recovery"]),
                               "recovery_ends": list(lim.get("recovery_ends", lim["recovery"])), "rounding": "whole percent",
                               "text": _curves.CRITERIA_ROUNDING}
            obj["limits"] = {"blank_signal": L["blank_signal"], "lob_signal": L["lob_signal"], "lod_signal": L["lod_signal"],
                             "lod": L["lod"], "lloq": lloq, "uloq": uloq, "basis": L["basis"]}
            internal.update({"s_all": s_all, "s_low": s_low, "lod_signal": L["lod_signal"], "lod": L["lod"], "lloq": lloq, "uloq": uloq})
            # grid with the 95% band of the curve
            xpos = np.array([q["nominal"] for q in obj["points"] if q["nominal"] and q["nominal"] > 0])
            if len(xpos):
                grid = np.logspace(math.log10(xpos.min()) - 0.7, math.log10(xpos.max()) + 0.3, 120)
                y = _curves.curve(grid, p)
                lo = hi = None
                if len(fit["boots"]):
                    band = _curves.curve(grid, fit["boots"])
                    lo, hi = np.percentile(band, [2.5, 97.5], axis=0)
                obj["grid"] = {"x": grid, "y": y, "lo": lo, "hi": hi}
            # quality and message
            n_lv = c.get("n_levels", 0)
            problems = []
            if n_lv < 5:
                problems.append(f"only {n_lv} standard levels have a usable well (five or more are needed for a reliable curve)")
            if rng_ is None:
                problems.append("no quantifiable range could be established")
            elif len([lv for lv in levels if rng_["lo"]["level"] <= lv["level"] <= rng_["hi"]["level"]]) < 3:
                problems.append("the quantifiable range spans fewer than three standard levels")
            crit = [b_ for b_ in fit["fit"].get("bound_names", []) if b_ in ("c", "b")]
            if crit:
                problems.append("the steepness or the position of the curve reached the limit allowed for it")
            if resid_sd > 0.08:
                problems.append(f"the standards scatter around the curve by {100 * (10 ** resid_sd - 1):.0f}% (residual standard deviation)")
            if not fit["fit"].get("weights_stable", True):
                problems.append("the weights taken from the fitted signal did not settle")
            if fit["boot_failed"] > 0.1 * max(self.n_boot, 1):
                problems.append(f"{fit['boot_failed']} of {self.n_boot} resampled fits failed")
            obj["quality"] = "check" if problems else "good"
            msg = []
            if problems:
                msg.append(f"The curve of {analyte} needs checking: " + "; ".join(problems) + ".")
            else:
                msg.append(f"The curve of {analyte} is well determined" + (f" from C{rng_['lo']['level']} to C{rng_['hi']['level']}." if rng_ else "."))
            if fallback:
                msg.append("There are no replicate wells, so the variability between wells was taken from the residuals of the fit.")
            msg.extend(notes)
            obj["message"] = " ".join(msg)
            # the faint curve with every point
            if c.get("akey"):
                fa = self._fits.get(c["akey"])
                if fa and "error" not in fa and len(xpos):
                    pa = fa["fit"]["params"]
                    obj["with_all_points"] = {"model": fa["model"], "params": {"a": pa[0], "d": pa[1], "c": pa[2], "b": pa[3], "g": pa[4]},
                                              "grid": {"x": obj["grid"]["x"], "y": _curves.curve(obj["grid"]["x"], pa)}}
            internal["loo"] = fit.get("loo", {})
            internal["add"] = fit.get("add", {})
            internal["used_wells"] = [q["well"] for q in obj["points"] if q["used"]]
            internal["extra_wells"] = [p_["well"] for p_ in c.get("extra", [])]
            internal["fkey"] = c.get("fkey")
            return obj, internal

    def _channel_check(self, s: dict, ctx: dict) -> dict:
        """How sharply the classification and the reporter channel are peaked among the beads in the ovals, pooled over the
        wells. The classification dye gives every bead code a narrow peak at the same level in every well; the reporter
        varies from bead to bead and from well to well. A broad classification channel together with a sharp reporter
        channel means that the two were exchanged."""
        key = _h(["channels", ctx.get("gate_keys"), s["channels"]])
        got = self._sigcache.get(key)
        if got is not None:
            return got
        wf = self._well_files(s)
        cl, rp = [], []
        for i, w in enumerate(sorted(ctx["gating"])[:24]):
            a = self.provider.arrays(wf[w]["file"]) if w in wf else None
            if not a or "rep" not in a:
                continue
            sel = np.flatnonzero(ctx["gating"][w]["size"] >= 0)
            if len(sel) > 1500:
                sel = np.random.default_rng(31 + i).choice(sel, 1500, replace=False)
            c, r = a["cls"][sel].astype(np.float64), a["rep"][sel].astype(np.float64)
            cl.append(np.log10(c[c > 0]))
            rp.append(np.log10(r[r > 0]))
        out = {"classification": None, "reporter": None}
        if cl and sum(len(x) for x in cl) >= 200:
            out = {"classification": _gating._sharpness(np.concatenate(cl)), "reporter": _gating._sharpness(np.concatenate(rp))}
        self._sigcache.put(key, out)
        return out

    @staticmethod
    def dye_withheld(s: dict, ctx: dict) -> dict:
        """Withhold only the identities still in doubt, including in calibration wells."""
        out = {}
        for w, g in (ctx.get("gating") or {}).items():
            held = {}
            for loss_only, iid in ((False, f"identity:{w}"), (True, f"gate:{w}:band-loss")):
                decision = s.get("resolved", {}).get(iid)
                if decision:
                    item = _review._dye_item(w, g, list(g["dye"]), s["panel"], loss_only=loss_only)
                    if item and decision.get("evidence") == item["evidence"]:
                        continue
                for chk in g["dye"].values():
                    if not loss_only:
                        held.update(dict.fromkeys(chk["uncertain"], "identity uncertain"))
                    for b in chk.get("capture", {}):
                        if (b not in chk["review"]) == loss_only:
                            held.setdefault(b, "not reportable")
            if held:
                out[w] = held
        return out

    def _quantities(self, s: dict, ctx: dict) -> None:
        """Concentration of every well and analyte, with its interval; cached per well, so that an edit of one well
        recomputes that well only."""
        min_beads = int(s["signal"]["min_beads"])
        wells = s["wells"]
        withheld = self.dye_withheld(s, ctx)
        conc = {}
        for key, (obj, it) in ctx["curves"].items():
            bead, set_ = obj["bead"], obj["set"]
            boots = it.get("boots", np.empty((0, 5)))
            s_all = it.get("s_all", float("nan"))
            s_all = s_all if (s_all is not None and np.isfinite(s_all)) else 0.0
            used = [q for q in obj["points"] if q["used"] and q["nominal"]]
            highest = max((q["nominal"] for q in used), default=None)
            top_signal = min((q["signal"] for q in used if q["nominal"] == highest), default=None)
            ckey = _h([key, top_signal, it.get("fkey"), it.get("ok"), it.get("lod_signal"), it.get("lod"), it.get("lloq"), it.get("uloq"), s_all, min_beads])
            members = [w for w in _plate.sort_wells(wells) if wells[w].get("type") not in (None, "empty") and wells[w].get("set", "1") == set_
                       and (w, bead) in ctx["signals"]]
            todo = []
            for w in members:
                r = ctx["signals"][(w, bead)]
                e = wells[w]
                wkey = _h([ckey, w, withheld.get(w, {}).get(bead), r["signal"], r["lo"], r["hi"], r["n_used"], e.get("type"), e.get("dilution"), e.get("expected"),
                           e.get("tolerance"), _panels.bead(s["panel"], bead)["analyte"]])
                hit = self._conccache.get(wkey)
                if hit is not None:
                    conc[(w, bead)] = hit
                else:
                    todo.append((w, wkey))
            draws_all = None
            if todo and it["ok"] and len(boots):
                sg = np.array([ctx["signals"][(w, bead)]["signal"] or np.nan for w, _k in todo], dtype=float)
                rows = [ctx["signals"][(w, bead)] for w, _k in todo]
                with np.errstate(all="ignore"):
                    own_lo = np.array([math.log10(sg[i] / r["lo"]) / 1.96 if (r["lo"] and r["lo"] > 0 and sg[i] > 0) else 0.0 for i, r in enumerate(rows)])
                    own_hi = np.array([math.log10(r["hi"] / sg[i]) / 1.96 if (r["hi"] and r["hi"] > 0 and sg[i] > 0) else 0.0 for i, r in enumerate(rows)])
                    # one standard normal number per well and resampled curve; the same curve draw serves every well
                    z = np.vstack([np.random.default_rng([12345, sum(ord(ch) for ch in key), _plate.WELLS.index(w)]).standard_normal(len(boots))
                                   for w, _k in todo])
                    s_lo = np.maximum(s_all, own_lo)[:, None]
                    s_hi = np.maximum(s_all, own_hi)[:, None]
                    ystar = sg[:, None] * 10 ** np.where(z < 0, z * s_lo, z * s_hi)
                    draws_all = _curves.inverse(ystar, boots[None, :, :])
            pct = None
            if draws_all is not None and len(todo):
                with np.errstate(all="ignore"):
                    pct = np.percentile(draws_all, [2.5, 97.5], axis=1, method="nearest")
            for i, (w, wkey) in enumerate(todo):
                e = wells[w]
                r = ctx["signals"][(w, bead)]
                stt, val, bound = _quant.status(r["signal"], r["n_used"], min_beads, it["ok"], it.get("p"), it.get("lod_signal"),
                                                it.get("lod"), it.get("lloq"), it.get("uloq"),
                                                top_signal=top_signal if e["type"] in ("sample", "control") else None,
                                                signal_hi=r["hi"])
                if bead in withheld.get(w, {}):
                    stt, val, bound = withheld[w][bead], None, None
                draws = None
                lo = hi = None
                if draws_all is not None and r["signal"] and r["signal"] > 0 and stt not in ("not reportable", "identity uncertain"):
                    draws = draws_all[i]
                    if stt in _quant.NUMERIC:
                        lo = float(pct[0, i]) if np.isfinite(pct[0, i]) else None
                        hi = float(pct[1, i]) if np.isfinite(pct[1, i]) else None
                dil = e.get("dilution")
                dil_eff = None if e["type"] in ("standard", "blank") else (float(dil) if dil else 1.0)
                rec = {"status": stt, "value": val, "bound": bound, "lo": lo, "hi": hi, "draws": draws, "dilution": dil_eff,
                       "curve": key, "signal": r["signal"], "n_used": r["n_used"], "id": wkey, "well": w}
                self._conccache.put(wkey, rec)
                conc[(w, bead)] = rec
        # wells whose set has no curve
        for (w, bead), r in ctx["signals"].items():
            if (w, bead) not in conc and wells.get(w, {}).get("type") not in (None, "empty"):
                conc[(w, bead)] = {"status": withheld.get(w, {}).get(bead, "not reportable"),
                                   "value": None, "bound": None, "lo": None, "hi": None, "draws": None,
                                   "dilution": None, "curve": None, "signal": r["signal"], "n_used": r["n_used"], "no_curve": True}
        # Add the unit-bearing target only after reporting status is final.
        # Never modify a cached record shared by another revision.
        for (w, bead), result in conc.items():
            e = wells[w]
            if e["type"] != "control" or not e.get("expected"):
                continue
            exp = e["expected"].get(bead, e["expected"].get(_panels.bead(s["panel"], bead)["analyte"]))
            if exp:
                recovery = None
                if result["status"] == "quantifiable":
                    adjusted = result["value"] * result["dilution"]
                    recovery = _curves.whole_percent(100. * adjusted / exp)
                conc[w, bead] = dict(result, expected=exp, expected_unit=s["panel"]["unit"], recovery=recovery)
        ctx["conc"] = conc
        # influence of every standard well: largest change of a sample concentration within the range
        for key, (obj, it) in ctx["curves"].items():
            if not it["ok"]:
                continue
            bead, set_ = obj["bead"], obj["set"]
            p = it["p"]
            samples = [(w, r) for (w, b), r in conc.items() if b == bead and r.get("curve") == key and r["status"] == "quantifiable"
                       and wells[w]["type"] in ("sample", "control")]
            if samples:
                sig = np.array([ctx["signals"][(w, bead)]["signal"] for w, _ in samples], dtype=float)
                ref = np.array([r["value"] for _, r in samples], dtype=float)
                basis = "samples"
            else:
                lo_, hi_ = it.get("lloq"), it.get("uloq")
                xs = [q["nominal"] for q in obj["points"] if q["nominal"] and q["nominal"] > 0]
                if not xs:
                    continue
                lo_ = lo_ or min(xs)
                hi_ = hi_ or max(xs)
                ref = np.logspace(math.log10(lo_), math.log10(hi_), 9)
                sig = _curves.curve(ref, p)
                basis = "grid"
            used = it["used_wells"]
            for m, pl in it.get("loo", {}).items():
                if m >= len(used):
                    continue
                w = used[m]
                new = _curves.inverse(sig, pl)
                with np.errstate(all="ignore"):
                    ch = np.abs(new / ref - 1.0) * 100.0
                ch = ch[np.isfinite(ch)]
                infl = float(ch.max()) if len(ch) else None
                for q in obj["points"]:
                    if q["well"] == w:
                        q["influence_pct"] = infl
                        q["influence_basis"] = basis
            for m, pl in it.get("add", {}).items():
                if m >= len(it["extra_wells"]):
                    continue
                w = it["extra_wells"][m]
                new = _curves.inverse(sig, pl)
                with np.errstate(all="ignore"):
                    ch = np.abs(new / ref - 1.0) * 100.0
                ch = ch[np.isfinite(ch)]
                for q in obj["points"]:
                    if q["well"] == w:
                        q["influence_pct"] = float(ch.max()) if len(ch) else None
                        q["influence_basis"] = basis

    # ------------------------------------------------------------------------------------------
    # Standard wells awaiting a decision
    # ------------------------------------------------------------------------------------------
    def _detect_pending(self, s: dict, ctx: dict) -> dict:
        """Standard wells that read out of order in the dilution series, or out of line with the curve fitted without them.

        Out of order: a well reads below every well of the next lower level, or above every well of the next higher
        level, by more than the tolerance (5%, or four between-well standard deviations where that is larger), where the
        lower level reads clearly above the blank. Out of line: read from the curve fitted without it, the well recovers
        less than 55% or more than 180% of its nominal concentration, where the curve is steep enough to tell. A pipetting
        error affects every analyte of a well, so a well is listed when it reads out of order for one analyte or out of
        line for two (one in panels of fewer than four analytes).
        """
        min_beads = int(s["signal"]["min_beads"])
        found: dict[str, dict] = {}
        line_hits: dict[str, dict] = {}
        for key, (obj, it) in ctx["curves"].items():
            bead, set_ = obj["bead"], obj["set"]
            by_level: dict[int, list[tuple[str, float]]] = {}
            for q in obj["points"]:
                ex = s["exclusions"].get(q["well"], {})
                if ex.get("all") or ex.get(bead):
                    continue
                r = ctx["signals"].get((q["well"], bead))
                if r is None or r["n_used"] < min_beads or not r["signal"] or r["signal"] <= 0:
                    continue
                by_level.setdefault(int(q["level"]), []).append((q["well"], r["signal"]))
            blank = it["p"][0] if it.get("ok") else (np.median([x for _w, x in by_level.get(0, [])]) if by_level.get(0) else None)
            s_all = it.get("s_all") if it.get("ok") else None
            s_all = s_all if (s_all is not None and np.isfinite(s_all)) else 0.03
            tol = max(0.05, 10 ** (4 * s_all) - 1)
            levels = sorted(by_level)
            for lo_l, hi_l in zip(levels[:-1], levels[1:]):
                lower, upper = by_level[lo_l], by_level[hi_l]
                if blank is None or not min(x for _w, x in lower) > 2.0 * blank:
                    continue
                for w, x in upper:
                    if x < (1 - tol) * min(v for _w, v in lower):
                        found.setdefault(w, {})[bead] = f"C{hi_l} reads {x:,.0f}, below every well of C{lo_l}"
                for w, x in lower:
                    if x > (1 + tol) * max(v for _w, v in upper):
                        found.setdefault(w, {})[bead] = f"C{lo_l} reads {x:,.0f}, above every well of C{hi_l}"
            if not it.get("ok"):
                continue
            used = it.get("used_wells", [])
            recs = []
            for m, pl in it.get("loo", {}).items():
                if m >= len(used):
                    continue
                w = used[m]
                q = next(q for q in obj["points"] if q["well"] == w)
                if not q["nominal"] or q["nominal"] <= 0 or not q["signal"] or q["signal"] <= 2.0 * it["p"][0]:
                    continue
                slope = float(_curves.loglog_slope(np.array([q["nominal"]]), pl)[0])
                if not (slope >= 0.25):
                    continue
                back = float(_curves.inverse(np.array([q["signal"]]), pl)[0])
                recs.append((w, q, back / q["nominal"] if np.isfinite(back) and back > 0 else float("inf")))
            # a well is out of line when it recovers outside 1.8-fold of its nominal value and well beyond the scatter of
            # the other standards of the same curve (four robust standard deviations of their log recoveries)
            lr = np.array([math.log10(r) for _w, _q, r in recs if np.isfinite(r)])
            for w, q, r in recs:
                others = np.array([math.log10(r2) for w2, _q2, r2 in recs if w2 != w and np.isfinite(r2)])
                spread = 1.4826 * float(np.median(np.abs(others - np.median(others)))) if len(others) >= 4 else 0.0
                limit = max(math.log10(1.8), 4.0 * spread)
                if not np.isfinite(r) or abs(math.log10(r)) > limit:
                    line_hits.setdefault(w, {})[bead] = (f"C{q['level']} reads like {r:.1f} times its nominal concentration "
                                                         "on the curve fitted without it" if np.isfinite(r) else
                                                         f"C{q['level']} reads above the top of the curve fitted without it")
            del lr
        n_beads = len(s["panel"]["beads"])
        need = 1 if n_beads < 4 else 2
        out = {}
        for w in set(found) | set(line_hits):
            beads = dict(line_hits.get(w, {}))
            beads.update(found.get(w, {}))
            if w in found or len(line_hits.get(w, {})) >= need:
                out[w] = {"beads": beads, "kind": "order" if w in found else "line"}
        return out

    def _pending(self, s: dict, ctx: dict) -> None:
        """Wells awaiting a decision, and for every curve that uses them, the alternative fit without each of them."""
        found = self._detect_pending(s, ctx)
        for w, v in found.items():
            v["evidence"] = _review._ev([w, s["wells"][w].get("level"), sorted(v["beads"]), sorted(v["beads"].values())])
        pend = {w: v for w, v in found.items() if not self._decided(s, w, v["evidence"])}
        ctx["pending"] = pend
        ctx["without"] = {}
        if not pend:
            return
        lim = s["limits"]
        problems, keys, alt = [], [], {}
        for key, c in ctx["curve_raw"].items():
            if c.get("no_top") or not ctx["curves"][key][1].get("ok"):
                continue
            used_w = [p_["well"] for p_ in c["points"] if p_["used"]]
            here = [w for w in sorted(pend, key=_plate.WELLS.index) if w in used_w]
            variants = [(w,) for w in here] + ([tuple(here)] if len(here) > 1 else [])
            for drop in variants:
                c2 = dict(c)
                c2["points"] = [dict(p_, used=False, reason="left out in the comparison: awaits a decision") if p_["well"] in drop and p_["used"]
                                else p_ for p_ in c["points"]]
                used = [p_ for p_ in c2["points"] if p_["used"]]
                c2["n_levels"] = len({p_["level"] for p_ in used if p_["level"] > 0})
                c2.pop("akey", None)
                if c2["n_levels"] < 4 or len(used) < 5:
                    continue
                x = np.array([p_["nominal"] for p_ in used], dtype=float)
                y = np.array([p_["signal"] for p_ in used], dtype=float)
                st = c["settings"]
                fkey = _h(["without", x.round(12).tolist(), y.tolist(), st["model"], st["weighting"], c2["n_levels"]])
                c2["fkey"] = fkey
                c2["extra"] = []
                alt[(key, drop)] = c2
                if self._fits.get(fkey) is None and fkey not in keys:
                    problems.append({"x": x, "y": y, "x_extra": np.empty(0), "y_extra": np.empty(0), "model": st["model"],
                                     "weighting": st["weighting"], "n_levels": c2["n_levels"], "seed": 11})
                    keys.append(fkey)
        if problems:
            try:
                for fk, r in zip(keys, _curves.fit_problems(problems, n_boot=0)):
                    self._fits.put(fk, r)
            except Exception:  # a numerical failure must not stop the analysis
                if self.strict:
                    raise
                log.exception("alternative fits failed")
                return
        for (key, drop), c2 in alt.items():
            groups = [(ws, v) for ws, v in self._replicate_groups(s, ctx, c2["bead"], c2["set"]) if not set(ws) & set(drop)]
            ctx["without"][(key, drop)] = self._finish_one(s, ctx, key, c2, groups, lim)

    def _decided(self, s: dict, well: str, evidence: str) -> bool:
        """Whether the operator decided on a standard well with the evidence as it stands now."""
        r = s.get("resolved", {}).get(f"std-order:{well}")
        return bool(r) and (r.get("evidence") is None or r.get("evidence") == evidence)

    def _largest_change(self, s: dict, ctx: dict, key: str, it2: dict, bead: str, lim2: dict | None = None) -> dict | None:
        """The largest change of a sample result between the curve with and without some standards, among the results that
        are quantifiable with both curves."""
        biggest = None
        lo2, hi2 = (lim2 or {}).get("lloq"), (lim2 or {}).get("uloq")
        for (w, b), r in ctx["conc"].items():
            if b != bead or r.get("curve") != key or s["wells"][w]["type"] not in ("sample", "control") or r["status"] != "quantifiable":
                continue
            v2 = float(_curves.inverse(np.array([r["signal"]]), it2["p"])[0])
            if lim2 is not None and not (lo2 is not None and hi2 is not None and lo2 <= v2 <= hi2):
                continue
            if np.isfinite(v2) and v2 > 0 and r["value"]:
                ch = 100.0 * (v2 / r["value"] - 1.0)
                if biggest is None or abs(ch) > abs(biggest["pct"]) or (abs(ch) == abs(biggest["pct"]) and w < biggest["well"]):
                    biggest = {"well": w, "pct": ch, "with": r["value"], "without": v2}
        return biggest

    def _pending_effects(self, s: dict, ctx: dict) -> None:
        """Attach to each curve the comparison without the wells awaiting a decision, one well at a time and together."""
        pend = ctx.get("pending", {})
        ctx["effects"] = {}
        for key, (obj, it) in ctx["curves"].items():
            obj["without_pending"] = None
            obj["waits_for"] = []
            here = [w for w in sorted(pend, key=_plate.WELLS.index) if w in it.get("used_wells", [])]
            if not here:
                continue
            per_well = {}
            for w in here:
                alt = ctx["without"].get((key, (w,)))
                if not alt:
                    continue
                obj2, it2 = alt
                per_well[w] = {"quality": obj2["quality"], "limits": obj2["limits"], "range_levels": it2.get("range_levels"),
                               "largest_change": self._largest_change(s, ctx, key, it2, obj["bead"], obj2["limits"]) if it2.get("ok") else None}
                ctx["effects"][(w, key)] = dict(per_well[w], with_quality=obj["quality"], with_limits=dict(obj["limits"]),
                                                with_range=it.get("range_levels"), bead=obj["bead"])
            joint = ctx["without"].get((key, tuple(here))) if len(here) > 1 else ctx["without"].get((key, (here[0],)))
            if not joint:
                continue
            obj2, it2 = joint
            obj["without_pending"] = {"wells": here, "model": obj2["model"], "params": obj2["params"],
                                      "grid": {"x": obj2["grid"]["x"], "y": obj2["grid"]["y"]} if obj2.get("grid") else None,
                                      "limits": obj2["limits"], "quality": obj2["quality"], "message": obj2["message"],
                                      "largest_change": self._largest_change(s, ctx, key, it2, obj["bead"], obj2["limits"]) if it2.get("ok") else None,
                                      "per_well": per_well}
            obj["waits_for"] = here
            obj["quality_with"] = obj["quality"]
            if obj["quality"] != "good" and obj2["quality"] == "good":
                analyte = _panels.bead(s["panel"], obj["bead"])["analyte"]
                ws = ", ".join(here)
                unit = s["panel"].get("unit", "")
                f = _quant.fmt
                rng_with = (f"quantifiable from {f(obj['limits']['lloq'])} to {f(obj['limits']['uloq'])} {unit}" if obj["limits"].get("lloq")
                            else "without a quantifiable range")
                rng_wo = (f"from {f(obj2['limits']['lloq'])} to {f(obj2['limits']['uloq'])} {unit}" if obj2["limits"].get("lloq") else "")
                obj["quality"] = "check"
                obj["message"] = (f"The curve of {analyte} waits for the decision on standard well{'s' if len(here) > 1 else ''} {ws}. "
                                  f"With {'them' if len(here) > 1 else 'it'}, the curve is {rng_with}; without "
                                  f"{'them' if len(here) > 1 else 'it'}, the curve is well determined {rng_wo}.").replace(" .", ".")

    def _samples(self, s: dict, ctx: dict) -> None:
        wells = s["wells"]
        # replicate groups by the complete content of the wells (type, name, group, dilution, level, set), in plate order
        by_tuple: dict[tuple, list[str]] = {}
        for w in _plate.sort_wells(wells):
            e = wells[w]
            if e.get("type") not in ("sample", "control"):
                continue
            by_tuple.setdefault(_plate.content_key(e, w), []).append(w)
        groups: dict[str, list[str]] = {}
        meta = {}
        used_keys: set[str] = set()
        for tup, ws in by_tuple.items():
            e = wells[ws[0]]
            name = e["name"] or f"unnamed well {ws[0]}"
            key = f"{name}|{e['group']}|{(e['dilution'] or 1.0):.12g}"
            if e.get("matrix"):
                key += f"|{e['matrix']}"
            if e["type"] == "control":
                key += "|control"
            if e.get("set", "1") != "1":
                key += f"|set {e['set']}"
            base, n = key, 2
            while key in used_keys:  # names that contain the separator could otherwise collide
                key = f"{base}#{n}"
                n += 1
            used_keys.add(key)
            groups[key] = ws
            meta[key] = {"key": key, "name": e["name"], "group": e["group"], "matrix": e.get("matrix", ""), "type": e["type"],
                         "dilution": e["dilution"] or 1.0, "set": e.get("set", "1")}
        ctx["samples"] = [dict(meta[k], wells=ws) for k, ws in groups.items()]
        how = s["quant"]["combine"]
        summary = {}
        for k, ws in groups.items():
            for b in s["panel"]["beads"]:
                ents = [ctx["conc"].get((w, b["id"])) for w in ws]
                ents = [e for e in ents if e]
                if not ents:
                    continue
                it = ctx["curves"].get(ents[0].get("curve") or "", (None, {}))[1]
                lim = {k_: it.get(k_) for k_ in ("lod", "lloq", "uloq")}
                skey = (how, tuple(e.get("id", id(e)) for e in ents), tuple(sorted(lim.items())))
                comb = self._sumcache.get(skey)
                if comb is None:
                    comb = _quant.combine(ents, how, lim)
                    self._sumcache.put(skey, comb)
                comb = dict(comb)
                sigs = [e["signal"] for e in ents if e["signal"] and e["status"] not in ("identity uncertain", "not reportable")]
                comb["signal_cv"] = float(100 * np.std(sigs, ddof=1) / np.mean(sigs)) if len(sigs) >= 2 and np.mean(sigs) > 0 else None
                comb["dilution"] = meta[k]["dilution"]
                comb["curve"] = ents[0].get("curve")
                summary[(k, b["id"])] = comb
        ctx["summary"] = summary
        # dilutions
        series: dict[tuple, list[str]] = {}
        for k, m in meta.items():
            # unnamed samples are never taken as dilutions of one another
            series.setdefault((m["name"], (m["group"], m["matrix"]), m["type"], m["set"]) if m["name"] else ("", k, m["type"], m["set"]),
                              []).append(k)
        dil = []
        fold = float(s["quant"]["dilution_fold"])
        for (name, _gm, _t, set_), keys in series.items():
            group, matrix = meta[keys[0]]["group"], meta[keys[0]]["matrix"]
            keys.sort(key=lambda k: meta[k]["dilution"])
            for b in s["panel"]["beads"]:
                cobj = ctx["curves"].get(curve_key(b["id"], set_))
                lloq = cobj[1].get("lloq") if cobj else None
                uloq = cobj[1].get("uloq") if cobj else None
                pts = []
                for k in keys:
                    sm = summary.get((k, b["id"]))
                    if not sm:
                        continue
                    d = meta[k]["dilution"]
                    pts.append({"dilution": d, "in_well": sm["value"], "adjusted": sm["value"] * d if sm["value"] is not None else None,
                                "adjusted_lo": sm["lo"] * d if sm.get("lo") is not None else None,
                                "adjusted_hi": sm["hi"] * d if sm.get("hi") is not None else None,
                                "status": sm["status"], "bound": sm["bound"], "adjusted_bound": sm["bound"] * d if sm["bound"] is not None else None,
                                "value": sm["value"], "key": k})
                qp = [p_ for p_ in pts if p_["status"] == "quantifiable" and p_["adjusted"]]
                q = [p_["adjusted"] for p_ in qp]
                max_fold = float(max(q) / min(q)) if len(q) >= 2 else None
                # dilutions disagree when they differ by more than the tolerance and their 95% intervals do not overlap
                disagree = False
                if max_fold is not None and max_fold > fold:
                    hi_p = max(qp, key=lambda p_: p_["adjusted"])
                    lo_p = min(qp, key=lambda p_: p_["adjusted"])
                    if ctx.get("intervals_pending") and (hi_p.get("adjusted_lo") is None or lo_p.get("adjusted_hi") is None):
                        # judged on the intervals, so only once they are complete
                        disagree = None
                    elif hi_p.get("adjusted_lo") is None or lo_p.get("adjusted_hi") is None or hi_p["adjusted_lo"] > lo_p["adjusted_hi"]:
                        disagree = True
                combined = float(np.exp(np.mean(np.log(q)))) if q and disagree is False else None
                sug = _quant.suggest_dilution(pts, lloq, uloq)
                dil.append({"name": name, "group": group, "matrix": matrix, "set": set_, "bead": b["id"],
                            "points": [{k_: v for k_, v in p_.items() if k_ not in ("value", "key")} for p_ in pts],
                            "max_fold": max_fold, "disagree": disagree, "combined": combined, "suggested_dilution": sug,
                            "keys": [p_["key"] for p_ in pts]})
        # a dilution effect that runs through the whole plate in one direction is one finding, not one per sample
        ctx["dilution_effect"] = effect = self._dilution_effect(s, ctx, dil, meta, groups)
        if effect:
            for d in dil:
                d["combined"] = None
                pts = [p_["dilution"] for p_ in d["points"]]
                if d.get("suggested_dilution") and pts and d["suggested_dilution"] < min(pts):
                    d["suggested_dilution"] = None
        ctx["dilutions"] = dil
        ctx["model_dependence"] = self._model_dependence(s, ctx, groups, meta)

    # ------------------------------------------------------------------------------------------
    # Compute
    # ------------------------------------------------------------------------------------------
    def _model_dependence(self, s: dict, ctx: dict, groups: dict, meta: dict) -> dict:
        """Sample results inside the quantifiable range whose concentration depends on the curve model: the chosen model
        and the other one (when it fits acceptably) read them more than 1.5-fold apart. Per curve: {bead, model,
        other_model, samples: [{key, wells, bead, value, other_value, model, other_model}]}, one entry per well (a replicate
        above the range does not hide the other), values in the well (other_value is None when the signal lies beyond the
        other curve)."""
        out = {}
        for key, (obj, it) in ctx["curves"].items():
            other = ((it.get("fit") or {}).get("other")) if it.get("ok") else None
            if not other:
                continue
            p2 = np.asarray(other["params"], dtype=float)
            bead = obj["bead"]
            found = []
            # judged well by well: a replicate that lies above the range does not hide the other one
            for k, ws in groups.items():
                if meta[k]["type"] != "sample":
                    continue
                for w in ws:
                    r = ctx["conc"].get((w, bead))
                    if r is None or r.get("curve") != key or r["status"] != "quantifiable" or not r["value"]:
                        continue
                    with np.errstate(all="ignore"):
                        v2 = float(_curves.inverse(np.array([r["signal"]], dtype=float), p2)[0])
                    value = float(r["value"])
                    other_value = v2 if (np.isfinite(v2) and v2 > 0) else None
                    if other_value is None or max(value / other_value, other_value / value) > 1.5:
                        found.append({"key": k, "wells": [w], "bead": bead, "value": value, "other_value": other_value,
                                      "model": obj["model"], "other_model": other["model"]})
            if found:
                out[key] = {"bead": bead, "model": obj["model"], "other_model": other["model"], "samples": found}
        return out

    def _dilution_effect(self, s: dict, ctx: dict, dil: list, meta: dict, groups: dict) -> dict | None:
        """A dependence of the adjusted concentration on the dilution that runs through most samples of the plate.

        Per sample (name and group) and analyte, the ratio of the adjusted concentrations of its highest and lowest dilution
        is taken from values inside the quantifiable range only; a sample's ratio is the median over its analytes. When at
        least five samples can be judged and at least 70% of them change in the same direction by more than 1.2-fold, the
        effect is returned with the samples that go against it. For each of these the likely cause is judged from the
        values before correction for dilution: when its more diluted wells read higher signals than its less diluted wells
        for most analytes, the wells were probably exchanged; otherwise the dilution in the plate map is probably wrong, and
        the fold change of the in-well concentrations is compared with the dilution the plate map gives."""
        series: dict[tuple, dict] = {}
        for d in dil:
            sid = (d["name"], d["group"], d.get("matrix", ""), d["set"]) if d["name"] else ("", tuple(d["keys"]), d["set"])
            grp = d["group"] + (f", {d['matrix']}" if d.get("matrix") else "")
            sr = series.setdefault(sid, {"ratios": {}, "inwell": [], "keys": set(), "label": (d["name"], grp)})
            sr["keys"].update(d["keys"])
            q = [p_ for p_ in d["points"] if p_["status"] == "quantifiable" and p_["adjusted"]]
            if len(q) >= 2:
                lo_d, hi_d = min(q, key=lambda p_: p_["dilution"]), max(q, key=lambda p_: p_["dilution"])
                if hi_d["dilution"] > lo_d["dilution"]:
                    sr["ratios"][d["bead"]] = hi_d["adjusted"] / lo_d["adjusted"]
                    sr["inwell"].append(lo_d["in_well"] / hi_d["in_well"])
        info = {}
        for k, sr in series.items():
            ks = sorted(sr["keys"], key=lambda x: meta[x]["dilution"])
            if len(ks) < 2 or meta[ks[-1]]["dilution"] <= meta[ks[0]]["dilution"]:
                continue
            klo, khi = ks[0], ks[-1]
            # signals before correction for dilution: the more diluted wells should read lower
            higher, folds = 0, []
            for b in s["panel"]["beads"]:
                slo = [ctx["signals"][(w, b["id"])]["signal"] for w in groups[klo] if ctx["signals"].get((w, b["id"]), {}).get("signal")]
                shi = [ctx["signals"][(w, b["id"])]["signal"] for w in groups[khi] if ctx["signals"].get((w, b["id"]), {}).get("signal")]
                cobj = ctx["curves"].get(curve_key(b["id"], meta[klo]["set"]))
                blank = cobj[1]["p"][0] if cobj and cobj[1].get("p") is not None else None
                if not slo or not shi or blank is None or max(np.mean(slo), np.mean(shi)) <= 2 * blank:
                    continue
                folds.append(float(np.mean(shi) / np.mean(slo)))
                higher += folds[-1] > 1.2
            r = float(np.exp(np.median(np.log(list(sr["ratios"].values()))))) if sr["ratios"] else None
            info[k] = {"ratio": r, "analyte_ratios": sr["ratios"], "inwell_fold": float(np.exp(np.median(np.log(sr["inwell"])))) if sr["inwell"] else None,
                       "nominal": meta[khi]["dilution"] / meta[klo]["dilution"], "lo": (meta[klo]["dilution"], groups[klo]),
                       "hi": (meta[khi]["dilution"], groups[khi]), "n_compared": len(folds), "n_higher": int(higher),
                       "signal_fold": float(np.exp(np.median(np.log(folds)))) if folds else None}
        judged = {k: v for k, v in info.items() if v["ratio"] is not None}
        if len(judged) < 5:
            return None
        up = [k for k, v in judged.items() if v["ratio"] > 1.2]
        down = [k for k, v in judged.items() if v["ratio"] < 1 / 1.2]
        swapped = {k for k, v in info.items() if v["n_compared"] >= 2 and v["n_higher"] >= 0.5 * v["n_compared"]}
        for side, follow, against in (("higher", up, down), ("lower", down, up)):
            follow = [k for k in follow if k not in swapped]
            if len(follow) < 0.7 * len(judged):
                continue
            exceptions = []
            for k in sorted(info, key=lambda x: (str(x[0]), str(x[1]))):
                v = info[k]
                exchanged = k in swapped
                if k in against or exchanged:
                    exceptions.append({"name": series[k]["label"][0], "group": series[k]["label"][1], "ratio": v["ratio"],
                                       "cause": "exchanged" if exchanged else "dilution",
                                       "lo_dilution": v["lo"][0], "hi_dilution": v["hi"][0], "lo_wells": v["lo"][1], "hi_wells": v["hi"][1],
                                       "n_higher": v["n_higher"], "n_compared": v["n_compared"], "signal_fold": v["signal_fold"],
                                       "inwell_fold": v["inwell_fold"], "nominal": v["nominal"]})
            per_sample = sorted(judged[k]["ratio"] for k in follow)
            per_analyte = sorted(r for k in follow for r in judged[k]["analyte_ratios"].values())
            inv = (lambda x: x) if side == "higher" else (lambda x: 1.0 / x)
            rng = lambda v: sorted([inv(v[0]), inv(v[-1])])
            return {"direction": side, "n": len(follow), "of": len(judged), "range": rng(per_sample), "range_sample": rng(per_sample),
                    "range_analyte": rng(per_analyte), "exceptions": exceptions,
                    "not_judged": sorted(f"{series[k]['label'][0]} ({series[k]['label'][1]})" if series[k]["label"][1] else str(series[k]["label"][0])
                                         for k in info if k not in judged)}
        return None

    def _context(self, state: dict, progress=None) -> dict:
        s = state["session"]
        base = _h({k: v for k, v in s.items() if k not in ("meta", "name", "created", "suggestions", "channel_detection")})
        ctx = self._ctx.get(base + ":full")
        if ctx is not None:
            return ctx
        if not self._in_compute:
            # helpers (gates, events, figures) do not need the intervals: any analysis of this state will do
            ctx = self._ctx.get(base + ":auto")
            if ctx is not None:
                return ctx
            self._mode = "auto"
        key = base + ":" + self._mode
        ctx = self._ctx.get(key)
        if ctx is not None:
            return ctx
        ctx = {"messages": []}
        if self._ready_channels(s):
            self._ensure(s)
        ctx["ready"] = bool(self._ready_channels(s) and _panels.usable(s.get("panel")))
        if ctx["ready"]:
            import time as _time

            ctx["timing"] = {}
            steps = (("gates", self._gate_wells), ("signals", self._signals), ("fits", self._curves),
                     ("curves", self._finish_curves), ("pending", self._pending), ("quantities", self._quantities),
                     ("effects", self._pending_effects), ("samples", self._samples))
            for k, (name, fn) in enumerate(steps):
                if progress:
                    progress({"gates": "gates placed", "signals": "signals measured", "fits": "curves fitted", "curves": "curves fitted",
                              "pending": "curves fitted", "quantities": "concentrations computed", "effects": "concentrations computed",
                              "samples": "concentrations computed"}[name], k, len(steps))
                t0 = _time.perf_counter()
                fn(s, ctx)
                ctx["timing"][name] = round(_time.perf_counter() - t0, 3)
            if progress:
                progress("concentrations computed", len(steps), len(steps))
        self._ctx.put(key, ctx)
        if not ctx.get("intervals_pending"):
            self._ctx.put(base + ":full", ctx)
        return ctx

    def compute(self, state: dict, progress=None, intervals: str = "auto") -> dict:
        """The complete analysis of a state: wells, signals, curves, concentrations, samples, dilutions, review items and guidance.

        `progress(phase, done, total)` is called between stages, if given. With `intervals="auto"`, when more than two
        curves must be fitted again at once, the point estimates are returned first, without confidence intervals, and
        the analysis carries `intervals_pending: true`; a second call with `intervals="full"` completes them.
        """
        with self._lock:
            s = state["session"]
            self._ensure(s)  # the provider must hold the channels of this state before any cached result is used
            base = _h([state.get("rev"), {k: v for k, v in s.items() if k not in ("created",)}])
            got = self._analysis.get(base + ":full")
            if got is not None:
                return got
            self._mode = "full" if intervals == "full" else "auto"
            self._in_compute = True
            key = base + ":" + self._mode
            got = self._analysis.get(key)
            if got is not None:
                self._mode, self._in_compute = "full", False
                return got
            try:
                import time as _time

                ctx = self._context(state, progress)
                if ctx.get("ready"):
                    plate = s["gates"]["plate"]
                    if plate and any(r and r.get("provenance") == "automatic" and not r.get("profile") for r in plate.values()):
                        # automatic ovals without their stored profile (a state written before profiles were kept): derive
                        # the plate structure now, so that a later change of tightness does not wait for it
                        self._structure(s)
                t0 = _time.perf_counter()
                an = self._assemble(state, ctx)
                ctx.setdefault("timing", {})["assemble"] = round(_time.perf_counter() - t0, 3)
                self.last_timing = dict(ctx.get("timing", {}))
            except Exception as exc:  # never stop the interface because of the data
                if self.strict:
                    raise
                log.exception("analysis failed")
                an = self._minimal(state, f"The analysis stopped with an unexpected error: {exc}")
            an = clean(an)
            self._analysis.put(key, an)
            if not an.get("intervals_pending"):
                self._analysis.put(base + ":full", an)
            self._mode = "full"
            self._in_compute = False
            return an

    def _minimal(self, state: dict, message: str) -> dict:
        s = state["session"]
        return {"rev": state.get("rev", 0), "axes": {}, "beads": [], "wells": [], "sets": ["1"],
                "signals": {"columns": [], "rows": []}, "curves": {}, "concentrations": {"columns": [], "rows": []},
                "samples": [], "summary": {"columns": [], "rows": []}, "dilutions": [], "plate": {},
                "review": [{"id": "engine:error", "severity": "decide", "stage": "plate", "title": "The analysis could not be completed",
                            "detail": message, "wells": [], "beads": [], "actions": [], "resolved": False}],
                "guidance": {k: message if k == "plate" else "" for k in ("plate", "gates", "signals", "curves", "results")},
                "files": {"clusters": [], "panels": [], "panel_fits": None, "shifted": [], "text": ""}, "name": s.get("name")}

    def _assemble(self, state: dict, ctx: dict) -> dict:
        s = state["session"]
        panel = s.get("panel")
        wf = self._well_files(s)
        an: dict = {"rev": state.get("rev", 0), "sets": ctx.get("sets", ["1"]), "intervals_pending": bool(ctx.get("intervals_pending"))}
        # axes
        rng = getattr(self.provider, "ranges", {}) or {}
        axes = {"scatter_max": float(max(rng.get("fsc", 0.0), rng.get("ssc", 0.0)) or 0.0), "cls_log": None, "rep_log": None,
                "rep_cofactor": ctx.get("cofactor", 1.0), "scatter_view": None}
        if ctx.get("ready") and ctx.get("gating"):
            xs, ys, cs, rs = [], [], [], []
            for w, g in ctx["gating"].items():
                a = self.provider.arrays(wf[w]["file"])
                sel = g["size"] >= 0
                xs.append(a["fsc"][sel][:500]); ys.append(a["ssc"][sel][:500])
                cs.append(a["cls"][g["bead"] >= 0][:500]); rs.append(a["rep"][g["bead"] >= 0][:500])
            xs, ys, cs, rs = (np.concatenate(v).astype(np.float64) if v else np.empty(0) for v in (xs, ys, cs, rs))
            if len(xs):
                axes["scatter_view"] = {"fsc": [0.0, float(np.percentile(xs, 99.5) * 1.6)], "ssc": [0.0, float(np.percentile(ys, 99.5) * 1.6)]}
            if len(cs):
                lc = np.log10(cs[cs > 0])
                axes["cls_log"] = [float(np.floor((np.percentile(lc, 0.5) - 0.3) * 10) / 10), float(np.ceil((np.percentile(lc, 99.5) + 0.3) * 10) / 10)]
            if len(rs):
                tr = _signals.transform(rs, ctx.get("cofactor", 1.0))
                axes["rep_log"] = [float(np.floor((np.percentile(tr, 0.2) - 0.3) * 10) / 10), float(np.ceil((np.percentile(tr, 99.8) + 0.3) * 10) / 10)]
        an["axes"] = axes
        # beads
        beads_out = []
        if panel:
            cls_ids = _panels.classes(panel)
            for b in panel["beads"]:
                ids = cls_ids[b["size"]]
                beads_out.append({"id": b["id"], "size": b["size"], "analyte": b["analyte"], "rank": ids.index(b["id"]), "of": len(ids),
                                  "top": b.get("top"), "unit": panel.get("unit", "pg/mL")})
        an["beads"] = beads_out
        # plate gates
        plate_g = {}
        if panel:
            for c in _panels.classes(panel):
                rec = s["gates"]["plate"].get(c)
                if rec:
                    plate_g[c] = {k: rec.get(k) for k in ("cx", "cy", "rx", "ry", "angle", "ref", "provenance", "tightness", "margin")}
                else:
                    plate_g[c] = None
        capture = {}
        if ctx.get("ready") and panel:
            for c in _panels.classes(panel):
                shares = [g["gates"][c]["outside"]["capture"] for g in ctx["gating"].values()
                          if (g["gates"].get(c, {}).get("outside") or {}).get("capture") is not None]
                capture[c] = float(np.median(shares)) if shares else None
        an["plate"] = {"capture": capture, "gates": plate_g, "bands": {b: [v["lo"], v["hi"]] for b, v in s["bands"]["plate"].items()},
                       "band_provenance": {b: v.get("provenance") for b, v in s["bands"]["plate"].items()},
                       "bead_threshold": max([float(r.get("bead_threshold", 0)) for r in s["gates"]["plate"].values()] or [0.0]),
                       "tightness": s["gating"]["tightness"]}
        # wells
        files_by_well = wf
        wells_out = []
        for w in _plate.WELLS:
            e = s["wells"].get(w) or _plate.blank_well()
            rec = files_by_well.get(w)
            g = ctx.get("gating", {}).get(w) if ctx.get("ready") else None
            entry = {"well": w, "type": e["type"], "label": _plate.well_label(e), "name": e.get("name", ""), "group": e.get("group", ""),
                     "matrix": e.get("matrix", ""),
                     "dilution": e.get("dilution"), "level": e.get("level"), "replicate": e.get("replicate"), "set": e.get("set", "1"),
                     "file": rec["file"] if rec else None, "order": rec.get("order") if rec else None,
                     "start_time": rec.get("start_time") if rec else None,
                     "n_events": rec["n_events"] if rec else 0, "n_bead_like": g["n_bead_like"] if g else None,
                     "n_in_gates": g["n_in_gates"] if g else None, "duration_s": None, "gates": {}, "bands": {}, "status": "empty" if not rec else "ok"}
            if rec:
                a = self.provider.arrays(rec["file"])
                if a and "t" in a and len(a["t"]):
                    entry["duration_s"] = float(a["t"].max() - a["t"].min())
            if g:
                for c, gg in g["gates"].items():
                    entry["gates"][c] = {"cx": gg.get("cx"), "cy": gg.get("cy"), "rx": gg.get("rx"), "ry": gg.get("ry"), "angle": gg.get("angle"),
                                         "placement": gg["placement"], "shift": gg.get("shift"), "displaced": gg.get("displaced"), "n": gg.get("n"),
                                         "outside": gg.get("outside")}
                    if gg.get("how"):
                        entry["gates"][c]["how"] = gg["how"]
                    if gg.get("holds"):
                        # the oval holds the cluster of another size class; an automatic oval then reports no beads
                        entry["gates"][c]["holds"] = gg["holds"]
                        entry["gates"][c]["withheld"] = bool(gg.get("withheld"))
                entry["bands"] = {b: list(v) for b, v in g["bands"].items()}
                entry["band_source"] = g["band_source"]
                entry["overlapping_ovals"] = g.get("overlap_ovals") or []
                jt = g.get("joint")
                if jt:
                    entry["clusters"] = {"positions": jt["positions"], "beads": jt["n"], "class_shift_pct": jt["class_shift_pct"],
                                         "moved": jt["moved"]}
            wells_out.append(entry)
        an["wells"] = wells_out
        # signals
        cols = ["well", "bead", "n", "n_used", "signal", "lo", "hi", "basis", "cv", "minority", "drift_pct", "median_all",
                "class_shift_pct", "saturated", "aggregates", "split", "choice"]
        rows = []
        for (w, b), r in sorted(ctx.get("signals", {}).items(), key=lambda kv: (_plate.WELLS.index(kv[0][0]), kv[0][1])):
            rows.append([w, b, r["n"], r["n_used"], r["signal"], r["lo"], r["hi"], r["basis"], r["cv"], r["minority"], r["drift_pct"],
                         r["median_all"], r.get("class_shift_pct"), r["saturated"], r.get("aggregates"), r["split"], r["choice"]])
        an["signals"] = {"columns": cols, "rows": rows}
        # curves
        an["curves"] = {k: obj for k, (obj, _it) in ctx.get("curves", {}).items()}
        # concentrations
        ccols = ["well", "bead", "in_well", "lo", "hi", "adjusted", "adjusted_lo", "adjusted_hi", "status", "bound", "adjusted_bound",
                 "dilution", "recovery", "expected", "expected_unit"]
        crow = []
        for (w, b), r in sorted(ctx.get("conc", {}).items(), key=lambda kv: (_plate.WELLS.index(kv[0][0]), kv[0][1])):
            d = r["dilution"]
            crow.append([w, b, r["value"], r["lo"], r["hi"], r["value"] * d if (d and r["value"] is not None) else None,
                         r["lo"] * d if (d and r["lo"] is not None) else None, r["hi"] * d if (d and r["hi"] is not None) else None,
                         r["status"], r["bound"], r["bound"] * d if (d and r["bound"] is not None) else None, d, r.get("recovery"),
                         r.get("expected"), r.get("expected_unit")])
        an["concentrations"] = {"columns": ccols, "rows": crow}
        an["samples"] = ctx.get("samples", [])
        scols = ["key", "bead", "n", "in_well", "adjusted", "cv", "signal_cv", "lo", "hi", "status", "bound", "adjusted_bound",
                 "adjusted_lo", "adjusted_hi", "n_numeric", "note", "n_used", "n_wells", "wells"]
        srow = []
        for (k, b), r in ctx.get("summary", {}).items():
            d = r["dilution"]
            srow.append([k, b, r["n"], r["value"], r["value"] * d if r["value"] is not None else None, r["cv"], r["signal_cv"], r["lo"], r["hi"],
                         r["status"], r["bound"], r["bound"] * d if r["bound"] is not None else None,
                         r["lo"] * d if r["lo"] is not None else None, r["hi"] * d if r["hi"] is not None else None,
                         r.get("n_numeric"), r.get("note", ""), len(r.get("wells_used") or []), r.get("n_wells"), r.get("wells_used") or []])
        an["summary"] = {"columns": scols, "rows": srow}
        an["dilutions"] = [{k: v for k, v in x.items() if k != "keys"} for x in ctx.get("dilutions", [])]
        # review and guidance
        import time as _time

        t0 = _time.perf_counter()
        try:
            an["files"] = self.files(s)
        except Exception as exc:  # a description of the files must never stop the analysis
            if self.strict:
                raise
            log.exception("description of the files failed")
            an["files"] = {"clusters": [], "panels": [], "panel_fits": None, "shifted": [], "text": f"The files could not be described: {exc}"}
        ctx.setdefault("timing", {})["files"] = round(_time.perf_counter() - t0, 3)
        if ctx.get("ready") and ctx.get("gating"):
            ctx["channel_check"] = self._channel_check(s, ctx)
        t0 = _time.perf_counter()
        items = _review.build(s, ctx, an, self)
        ctx.setdefault("timing", {})["review"] = round(_time.perf_counter() - t0, 3)
        resolved = s.get("resolved", {})
        for it in items:
            r = resolved.get(it["id"])
            if r:
                if r.get("evidence") is None or r.get("evidence") == it.get("evidence"):
                    it["resolved"] = True
                    it["resolution"] = r.get("resolution")
                    it["note"] = r.get("note", "")
                else:
                    it["resolved"] = False
                    it["reopened"] = True
                    it["detail"] += " This item was resolved before, but the evidence has changed since."
        an["review"] = items
        sev = {"decide": 2, "look": 1, "note": 0}
        worst: dict[str, int] = {}
        for it in items:
            if it.get("resolved") or it["severity"] == "note":
                continue
            for w in it.get("wells", []):
                worst[w] = max(worst.get(w, 0), sev[it["severity"]])
        for entry in an["wells"]:
            if entry["file"]:
                entry["status"] = {2: "decide", 1: "look", 0: "ok"}[worst.get(entry["well"], 0)]
        an["guidance"] = _review.guidance(s, ctx, an)
        return an

    # ------------------------------------------------------------------------------------------
    # Previews, stages, and data for plots
    # ------------------------------------------------------------------------------------------
    def preview(self, state: dict, edits: list[dict]) -> dict:
        """The analysis after some edits, without keeping them, and the concentrations that would change."""
        with self._lock:
            before = self.compute(state)
            new_state = self.apply(state, edits, by="preview", source="preview")
            after = self.compute(new_state)
            changes = []

            def table(an, part, idx_key):
                cols = an[part]["columns"]
                out = {}
                for row in an[part]["rows"]:
                    r = dict(zip(cols, row))
                    out[(r[idx_key], r["bead"])] = r
                return out

            for part, idx_key, label in (("concentrations", "well", "well"), ("summary", "key", "sample")):
                tb, ta = table(before, part, idx_key), table(after, part, idx_key)
                for k in sorted(set(tb) | set(ta), key=str):
                    b, a = tb.get(k, {}), ta.get(k, {})
                    vb, va = b.get("in_well"), a.get("in_well")
                    pct = None
                    if vb and va:
                        pct = 100.0 * (va / vb - 1.0)
                    if (pct is not None and abs(pct) >= 0.1) or b.get("status") != a.get("status"):
                        changes.append({label: k[0], "bead": k[1], "before": vb, "after": va, "pct": pct,
                                        "status_before": b.get("status"), "status_after": a.get("status")})
            changes.sort(key=lambda c: -(abs(c["pct"]) if c["pct"] is not None else 1e9))
            return {"analysis": after, "changes": clean(changes[:1000]), "effects": self.effects(state, new_state, edits)}

    def gate_counts(self, state: dict, tightness: float) -> dict:
        """Plate ovals at another tightness and the number of gated beads per well and size class, without applying anything.

        Returns {"tightness", "gates": {class: ellipse}, "counts": {well: {class: n}}, "current": {well: {class: n}}}.
        """
        with self._lock:
            self._ensure(state["session"])
            s = state["session"]
            if not _panels.usable(s.get("panel")) or not self._ready_channels(s):
                return {"tightness": tightness, "gates": {}, "counts": {}, "current": {}}
            self._ensure(s)
            st = self._structure(s)
            gates, _msgs = _gating.plate_gates(st, float(tightness), float(s["gating"]["margin"]))
            classes = st["classes"]
            ctx = self._context(state)
            wf = self._well_files(s)
            out_g, counts, current = {}, {}, {}
            bands = {}
            for b in s["panel"]["beads"]:
                v = s["bands"]["plate"].get(b["id"])
                if v:
                    bands.setdefault(b["size"], []).append((v["lo"], v["hi"]))
            for k, c in enumerate(classes):
                if k < len(gates) and gates[k] is not None:
                    out_g[c] = gates[k].to_dict()
            for w, g in ctx.get("gating", {}).items():
                a = self.provider.arrays(wf[w]["file"])
                counts[w], current[w] = {}, {}
                for k, c in enumerate(classes):
                    current[w][c] = int(g["gates"][c].get("n") or 0)
                    gg = g["gates"][c]
                    if c not in out_g or gg["placement"] == "operator":
                        counts[w][c] = current[w][c]
                        continue
                    rec = s["gates"]["plate"].get(c)
                    e = gates[k]
                    if gg["placement"] == "cluster" and rec:
                        off_old = np.array([rec["cx"], rec["cy"]]) - np.asarray(rec["ref"])
                        m = np.array([gg["cx"], gg["cy"]]) - off_old
                        off = np.array([e.cx, e.cy]) - np.asarray(st["locators"][k]["ref"])
                        e = e.moved_to(m[0] + off[0], m[1] + off[1])
                    inside = e.contains(a["fsc"], a["ssc"])
                    cl = a["cls"][inside]
                    inband = np.zeros(len(cl), dtype=bool)
                    for lo, hi in bands.get(c, []):
                        inband |= (cl >= lo) & (cl < hi)
                    counts[w][c] = int(inband.sum())
                    current[w][c] = int(np.isin(g["bead"], [ctx["bead_index"][b] for b in _panels.classes(s["panel"])[c]]).sum())
            return clean({"tightness": float(tightness), "gates": out_g, "counts": counts, "current": current})

    @staticmethod
    def _edited_wells(edits: list[dict]) -> set:
        from .fcs import normalize_well

        def norm(w):
            return normalize_well(str(w)) or str(w)

        out = set()
        for e in edits:
            for k in ("well", "scope"):
                v = e.get(k)
                if isinstance(v, list):
                    out |= {norm(x) for x in v}
                elif isinstance(v, str) and v != "plate":
                    out.add(norm(v))
            for k in ("wells", "ellipses"):
                if isinstance(e.get(k), dict):
                    out |= {norm(x) for x in e[k]}
            if isinstance(e.get("ellipses_by_size"), dict):
                for ells in e["ellipses_by_size"].values():
                    out |= {norm(x) for x in ells}
        return out

    @staticmethod
    def _edited_beads(edits: list[dict]) -> set | None:
        """The beads that a list of edits concerns, or None when an edit concerns every bead."""
        out = set()
        for e in edits:
            b = e.get("bead")
            bs = e.get("beads")
            if isinstance(bs, list) and bs:
                out |= set(bs)
            elif isinstance(b, str) and b and b != "all":
                out.add(b)
            else:
                return None
        return out

    def effects(self, before: dict, after: dict, edits: list[dict]) -> list[dict]:
        """What an edit changes beyond the wells it names: {"rows": results in other wells whose status or displayed value
        changes (the value with three significant figures, or the bound of a censored value), for the analytes that the
        edits concern, with old and new status, value and bound; "limits": the limits that moved, [{bead, analyte, set,
        limit ("lod", "lloq" or "uloq"), before, after, n}], n being the results that changed status across that limit}.
        An edit of one well can move the curve and the limits of an analyte for the whole plate."""
        a0, a1 = self.compute(before), self.compute(after)
        named = self._edited_wells(edits)
        concerned = self._edited_beads(edits)
        names = {b["id"]: b["analyte"] for b in a1["beads"]}

        def rows(an):
            cols = an["concentrations"]["columns"]
            return {(r[0], r[1]): dict(zip(cols, r)) for r in an["concentrations"]["rows"]}

        def shown(x):
            st = x.get("status")
            if st in _quant.NUMERIC and x.get("in_well") is not None:
                return _quant.fmt(x["in_well"])
            if st in ("below LOD", "above ULOQ"):
                return ("< " if st == "below LOD" else "> ") + _quant.fmt(x.get("bound"))
            return ""

        r0, r1 = rows(a0), rows(a1)
        out = []
        for k in sorted(set(r0) | set(r1), key=lambda k: (_plate.WELLS.index(k[0]), k[1])):
            if k[0] in named or (concerned is not None and k[1] not in concerned):
                continue
            x0, x1 = r0.get(k, {}), r1.get(k, {})
            if x0.get("status") != x1.get("status") or shown(x0) != shown(x1):
                v0, v1 = x0.get("in_well"), x1.get("in_well")
                out.append({"well": k[0], "bead": k[1], "analyte": names.get(k[1], k[1]), "status_before": x0.get("status"),
                            "status_after": x1.get("status"), "before": v0, "after": v1,
                            "bound_before": x0.get("bound"), "bound_after": x1.get("bound"),
                            "pct": 100.0 * (v1 / v0 - 1.0) if (v0 and v1) else None})
        # limits that moved, and how many results changed status across each of them
        across = {"lod": {"below LOD", "detected, below LLOQ"}, "lloq": {"detected, below LLOQ", "quantifiable"},
                  "uloq": {"quantifiable", "above ULOQ"}}
        limits = []
        for key in sorted(set(a0["curves"]) & set(a1["curves"])):
            c0, c1 = a0["curves"][key], a1["curves"][key]
            bead = c1.get("bead", key)
            if concerned is not None and bead not in concerned:
                continue
            for lim in ("lod", "lloq", "uloq"):
                b, a = (c0.get("limits") or {}).get(lim), (c1.get("limits") or {}).get(lim)
                if _quant.fmt(b) == _quant.fmt(a):
                    continue
                n = sum(1 for r in out if r["bead"] == bead and {r["status_before"], r["status_after"]} == across[lim])
                limits.append({"bead": bead, "analyte": names.get(bead, bead), "set": c1.get("set", "1"), "limit": lim,
                               "before": b, "after": a, "n": n})
        return clean({"rows": out, "limits": limits})

    def stages(self, state: dict) -> dict:
        """State of each step for the top bar: "todo", "ready" or "attention"."""
        an = self.compute(state)
        s = state["session"]
        out = {}
        open_items = [i for i in an["review"] if not i.get("resolved") and i["severity"] in ("decide", "look")]
        for stage in ("plate", "gates", "signals", "curves", "results"):
            todo = False
            if stage == "plate":
                todo = not _panels.usable(s.get("panel")) or not any(e.get("type") == "standard" for e in s["wells"].values())
            elif stage == "gates":
                todo = not s["gates"]["plate"]
            elif stage in ("signals", "curves", "results"):
                todo = not an["curves"]
            if todo:
                out[stage] = "todo"
            elif any(i["stage"] == stage for i in open_items):
                out[stage] = "attention"
            else:
                out[stage] = "ready"
        return out

    def labels(self, state: dict, well: str) -> dict:
        """Events of one well with their size class and bead labels (for figures)."""
        with self._lock:
            self._ensure(state["session"])
            ctx = self._context(state)
            a = self._arrays(state["session"], well)
            g = ctx.get("gating", {}).get(well)
            if not a or g is None:
                return {}
            return {"fsc": a["fsc"], "ssc": a["ssc"], "cls": a["cls"], "rep": a["rep"], "t": a.get("t"), "size": g["size"], "bead": g["bead"],
                    "gates": g["gates"], "bands": g["bands"], "beads": [b["id"] for b in state["session"]["panel"]["beads"]],
                    "classes": list(_panels.classes(state["session"]["panel"]))}

    def ridges(self, state: dict, bead: str, set_: str = "1") -> dict:
        """Reporter distributions of one analyte in every well, on the common reporter scale."""
        with self._lock:
            self._ensure(state["session"])
            an = self.compute(state)
            ctx = self._context(state)
            s = state["session"]
            if not ctx.get("ready"):
                return {"bead": bead, "x": [], "wells": [], "order": []}
            w_cof = ctx.get("cofactor", 1.0)
            lo, hi = an["axes"]["rep_log"] or [0.0, 6.0]
            grid = np.linspace(lo, hi, 160)
            step = grid[1] - grid[0]
            bi = ctx["bead_index"][bead]
            out = []
            sig = {(r[0], r[1]): r for r in an["signals"]["rows"]}
            cols = an["signals"]["columns"]
            wf = self._well_files(s)
            for w, g in ctx["gating"].items():
                a = self.provider.arrays(wf[w]["file"])
                v = a["rep"][g["bead"] == bi].astype(np.float64)
                tv = _signals.transform(v, w_cof)
                h, _ = np.histogram(tv, bins=np.append(grid - step / 2, grid[-1] + step / 2))
                from scipy.ndimage import gaussian_filter1d

                dens = gaussian_filter1d(h.astype(float), 0.04 / step)
                mx = dens.max()
                e = s["wells"].get(w) or _plate.blank_well()
                r = dict(zip(cols, sig.get((w, bead), [None] * len(cols))))
                out.append({"well": w, "type": e["type"], "label": _plate.well_label(e), "level": e.get("level"), "name": e.get("name"),
                            "group": e.get("group"), "dilution": e.get("dilution"), "set": e.get("set", "1"), "n": int(len(v)),
                            "signal": r.get("signal"), "lo": r.get("lo"), "hi": r.get("hi"),
                            "signal_t": float(_signals.transform(r["signal"], w_cof)) if r.get("signal") is not None else None,
                            "density": (dens / mx if mx > 0 else dens).round(4)})

            def order_key(x):
                t = {"blank": 0, "standard": 0, "control": 1, "sample": 2}.get(x["type"], 3)
                return (t, x["level"] if x["level"] is not None else 0, x["group"] or "", x["name"] or "", x["dilution"] or 0, _plate.WELLS.index(x["well"]))

            out.sort(key=order_key)
            analyte = _panels.bead(s["panel"], bead)["analyte"]
            return clean({"bead": bead, "analyte": analyte, "x": grid, "values": _signals.untransform(grid, w_cof), "cofactor": w_cof,
                          "scale": "log10 of the reporter signal (linear near zero when the instrument records negative values)",
                          "wells": out, "order": [x["well"] for x in out]})

    def events(self, state: dict, wells: list[str] | str, max_n: int = 6000) -> tuple[dict, list[np.ndarray]]:
        """Events of wells as float32 planes: fsc, ssc, cls, rep, t, gate (size class index or -1), bead (bead index or -1).

        A request for a single well returns all its events, up to 50,000, so that no event at the border of a gate is hidden.
        """
        with self._lock:
            self._ensure(state["session"])
            s = state["session"]
            ctx = self._context(state)
            wf = self._well_files(s)
            if wells == "*" or wells == ["*"]:
                wells = _plate.sort_wells(wf)
            elif isinstance(wells, str):
                wells = [w for w in wells.split(",") if w]
            if len(wells) == 1:
                max_n = max(int(max_n), 50000)
            fields = ["fsc", "ssc", "cls", "rep", "t", "gate", "bead"]
            blocks, hdr, offset = [], [], 0
            for i, w in enumerate(wells):
                a = self._arrays(s, w)
                if not a:
                    continue
                n_all = len(a["fsc"])
                idx = np.arange(n_all)
                if n_all > max_n:
                    idx = np.sort(np.random.default_rng(i + 7).choice(n_all, int(max_n), replace=False))
                g = ctx.get("gating", {}).get(w)
                planes = [a["fsc"][idx], a["ssc"][idx], a["cls"][idx], a["rep"][idx],
                          a["t"][idx] if "t" in a else idx.astype(np.float32),
                          g["size"][idx].astype(np.float32) if g else np.full(len(idx), -1, np.float32),
                          g["bead"][idx].astype(np.float32) if g else np.full(len(idx), -1, np.float32)]
                hdr.append({"well": w, "n": int(len(idx)), "n_total": int(n_all), "offset": offset})
                for p in planes:
                    blocks.append(np.ascontiguousarray(p, dtype="<f4"))
                offset += 4 * len(idx) * len(fields)
            header = {"wells": hdr, "fields": fields, "dtype": "f4",
                      "layout": "for each well, one plane per field in the order of `fields`, each of n float32 values; offsets in bytes from the start of the data",
                      "beads": [b["id"] for b in s["panel"]["beads"]] if s.get("panel") else [],
                      "classes": list(_panels.classes(s["panel"])) if s.get("panel") else []}
            return header, blocks
