"""Command line.

    python -m legendplex_analyzer                 start the application and open it in the browser (same as `serve`)
    python -m legendplex_analyzer serve [...]     start the application
    python -m legendplex_analyzer run FOLDER      analyse a folder of FCS files without the interface
    python -m legendplex_analyzer demo FOLDER     write a simulated plate into FOLDER
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path


def _run(args) -> int:
    from .engine import analysis, importer, panels, plate, session

    state, provider = importer.open_folder(args.folder)
    eng = analysis.Engine(provider, n_boot=args.bootstrap)

    def fail(what: str, path, exc) -> int:
        # a file that was named on the command line and cannot be applied ends the run: no silent fall-back to the
        # panel or layout found in the folder
        print(f"The {what} {path} could not be applied: {exc}", file=sys.stderr)
        print("Nothing was written.", file=sys.stderr)
        return 2

    if args.panel:
        try:
            state = eng.apply(state, [{"type": "set_panel", "panel": panels.read_panel(args.panel)}], by="batch",
                              source="batch", reason="Applied from the command line.")
        except (ValueError, OSError) as exc:
            return fail("panel", args.panel, exc)
    if args.layout:
        # read as the folder import reads a layout (the same notes and items); it replaces the plate map of the folder
        try:
            levels = state["session"]["panel"]["standards"]["levels"] if state["session"]["panel"] else 8
            edit = importer.layout_edit(args.layout, levels)
            clear = {"type": "set_wells", "wells": {w: None for w in state["session"]["wells"]}}
            state = eng.apply(state, [clear, edit], by="batch", source="layout file", reason=f"Read from {Path(args.layout).name}.")
        except (ValueError, OSError) as exc:
            return fail("layout", args.layout, exc)
    if args.edits:
        try:
            edits = []
            with open(args.edits, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line and not line.startswith("#"):
                        edits.append(json.loads(line))
            if edits:
                state = eng.apply(state, edits, by="batch", source="batch", reason="Applied from the command line.")
        except (ValueError, OSError) as exc:
            return fail("edits file", args.edits, exc)
    # complete intervals: the review items that depend on them are judged as in the application
    an = eng.compute(state, intervals="full")
    out = Path(args.out or (Path(args.folder) / "results"))
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "analysis.json", "w", encoding="utf-8") as f:
        json.dump(an, f, ensure_ascii=False, indent=1)
    with open(out / "review.json", "w", encoding="utf-8") as f:
        json.dump(an["review"], f, ensure_ascii=False, indent=1)
    session.save(session.History(state), out)
    # the same table as the application's export (type, name, group, matrix, dilution, calibration set ...), with text
    # that a spreadsheet would read as a formula protected
    from .export import workbook as _wb

    (out / "results.csv").write_text(_wb.results_csv(state, an), encoding="utf-8")
    try:
        from .export import workbook  # optional: the workbook writer of the application

        if hasattr(workbook, "write"):
            workbook.write(state, an, out / "results.xlsx")
    except Exception:  # the workbook is optional for the batch command
        pass
    n_open = sum(1 for i in an["review"] if not i.get("resolved") and i["severity"] != "note")
    print(f"Analysed {sum(1 for x in an['wells'] if x['file'])} wells; results written to {out}.")
    print(f"{n_open} item{'s' if n_open != 1 else ''} to review (also in review.json):")
    for i in an["review"]:
        if not i.get("resolved") and i["severity"] != "note":
            print(f"  [{i['severity']}] {i['title']}")
    for k, v in an["guidance"].items():
        print(f"  {k}: {v['plain'] if isinstance(v, dict) else v}")
    return 0


def _demo(args) -> int:
    from .engine import simulate

    files, truth = simulate.make_plate(simulate.DESIGNS[args.design], args.instrument, args.seed,
                                       [] if args.clean else None, folder=args.folder)
    print(f"Wrote {len(files)} simulated wells, layout.csv and panel.yaml to {args.folder}.")
    if args.truth:
        with open(Path(args.folder) / "truth.csv", "w", encoding="utf-8", newline="") as f:
            w = csv.writer(f)
            keys = ["well", "bead", "type", "n_true", "n_core", "signal", "conc"]
            w.writerow(keys)
            for r in truth["beads"]:
                w.writerow([r[k] for k in keys])
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="legendplex_analyzer", description="Analysis of LEGENDplex bead immunoassays from FCS files.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="start the application (default)", add_help=False)
    r = sub.add_parser("run", help="analyse a folder of FCS files without the interface")
    r.add_argument("folder")
    r.add_argument("--panel", help="panel file (YAML or CSV); otherwise a panel.yaml in the folder is used")
    r.add_argument("--layout", help="plate map (CSV or XLSX); otherwise a layout file in the folder is used")
    r.add_argument("--edits", help="file with one edit (JSON) per line, applied in order")
    r.add_argument("--out", help="folder for the results (default: FOLDER/results)")
    r.add_argument("--bootstrap", type=int, default=1000, help="number of resampled fits per curve (default 1000)")
    d = sub.add_parser("demo", help="write a simulated plate")
    d.add_argument("folder")
    d.add_argument("--instrument", default="lin20", help="log4, lin18, lin20, lin22 or lin24 (default lin20)")
    d.add_argument("--seed", type=int, default=1)
    d.add_argument("--design", default="demo", choices=["demo", "single", "mix4"],
                   help="demo (13 analytes), single (one analyte) or mix4 (a custom mix of four beads); default demo")
    d.add_argument("--clean", action="store_true", help="without the demonstration defects")
    d.add_argument("--truth", action="store_true", help="also write the true values (truth.csv)")
    if not argv or argv[0] not in ("run", "demo", "serve", "-h", "--help"):
        argv = ["serve"] + argv
    if argv[0] == "serve":
        from .server.app import main as serve_main

        return int(serve_main(argv[1:]) or 0)
    args = p.parse_args(argv)
    if args.cmd == "run":
        return _run(args)
    if args.cmd == "demo":
        return _demo(args)
    p.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
