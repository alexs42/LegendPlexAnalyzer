# Check the portable Windows application in Edge

Use an isolated Windows test account, installed Edge and a system Python 3.14 for the browser driver. The application and the non-browser tests run with the interpreter from the portable ZIP. Use only invented inputs. The live cases use the OpenAI-compatible vision model at `http://127.0.0.1:18010/v1`. It must support model listing, chat completions and four images in a request. The outside cases record requests with a loopback mock. They need no outside account or credentials.

## Build and stage on Linux

From the project root, use a new label for each release. Run these commands in the analysis environment with the test extras, the browser driver and colorama available. The download step collects Windows test writers and their dependencies. They are extracted into the temporary test home and never installed into the application. The application supplies its own readers.

```sh
export PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export W="$PWD/work/winpass2"
mkdir -p "$W/wheels"
bash packaging/build.sh dev x3
python -m pip download --only-binary=:all: --no-deps --python-version 3.12 --platform win_amd64 \
  --dest "$W/wheels" python-docx==1.2.0 python-pptx==1.0.2 reportlab==5.1.3 \
  xlsxwriter==3.3.7 lxml==6.2.1 charset-normalizer==3.4.4
python -B packaging/windows/prepare.py dev "$W/rigtests" "$W/wheels"
PYTHONPATH=dev python -B dev/tests/web/design_files.py "$W/documents"
PYTHONPATH=dev python -B - <<'PY'
import os
from pathlib import Path
from legendplex_analyzer.engine.simulate import DESIGNS, make_plate
for key, name in [('demo', 'demo plate'), ('single', 'single kit'), ('mix4', 'mix of four')]:
    make_plate(DESIGNS[key], folder=Path(os.environ['W']) / 'plates' / name)
PY
```

Use the same PDFium and Pillow releases as the build for the reference extraction. Copy the contents of `rigtests` into `%TEMP%\lpa-win\tests`. Copy `plates` and `documents` beside it, preserving the file names and the generated `linux.json`. Keep the layout and panel files. The runner makes its own copies of the raw events without those files.

Verify the ZIP checksum and extract it into a fresh staging directory. Compare every extracted file with its SHA-256 in `MANIFEST.json` and check that the manifest is the only unlisted file. With the watcher idle, move the previous `LegendPlex Analyzer` aside and put the freshly extracted folder at that path in the rig. This avoids stale code and libraries. Check `VERSION.txt`.

For a new rig, install the browser driver separately and prepare the output folder.

```powershell
Set-Location "$env:TEMP\lpa-win"
py -3.14 -m pip install --target pw playwright
New-Item -ItemType Directory -Force out | Out-Null
```

## Request a run

Leave out `tests\select.txt` for all 15 cases. For a retry, put the case names separated by spaces in that file, encoded as UTF-8. Wait for completion before replacing any files. A complete live check can take most of an hour. Use the new completion marker and check the build and exit code in the summary. The watcher can leave the exit number blank in the marker itself.

```powershell
$started = Get-Date
New-Item -ItemType File run.request | Out-Null
do {
    Start-Sleep -Seconds 5
    $done = Get-Item out\run.done -ErrorAction SilentlyContinue
} until ($done -and $done.LastWriteTime -ge $started)
Get-Content out\run.log -Tail 12
Get-Content out\run.err
Get-Content out\summary.json
```

Without a watcher, start the runner directly in the rig and check its exit code.

```powershell
py -3.14 -X utf8 -u tests\run_all.py > out\run.log 2> out\run.err
$LASTEXITCODE
```

Every case has its own temporary home, settings and sessions under `out`. The live cases run sequentially. Browser cases visit the one-use address printed by the packaged server. Keep traces and screenshots local. For each case inspect the current run’s JSON, screenshots and `walk.json` where applicable. Check that all browser cases have zero page and console errors, failed requests and error responses. The summary counts actions, distinct control labels and downloads across traces. It includes the second browser used after restart.

## Check the document cases

| Case | Expected evidence |
|---|---|
| `readers` | The bundled interpreter reads the same 11 files. Compare `out/readers/windows.json` with `documents/linux.json`. The comparison excludes the random attachment ID. It includes the complete text, cells, page order, metadata, warnings, dimensions, decoded pixel hashes and four rejection messages. |
| `tables` | With no model connected, attach the CSV, check its two well entries, change a dilution in the form and drop the spreadsheet. Select just the spreadsheet and propose again. Neither the first proposal nor the correction should survive. Dismiss the second proposal, select both tables, accept eight fields and undo them. |
| `refusals` | Try a damaged PDF, empty CSV, 40 MiB file and PNG with a PDF extension. Each attempt must leave the tray empty and give an explanation. The oversized file stops before upload. |
| `document_preview` | Inspect all seven readings, including Unicode names and spaces. Before **Send this**, inspect **Design pages** and all four images. The recorder must still be empty. Check the approved body byte for byte. File names and local spreadsheet contents must be absent. A wrong model reading of B4 and two picture-only values stay open. Check the reasons under **Not filled**. In a separate turn leave a typed D6 value waiting. Confirm that D7 applies first, then **Keep** D6 and undo just that decision. |
| `documents` | Attach the PDF, slides and word-processing file by button. Drop the workbook, CSV, PNG and JPEG. Open each name and check text, tables and pictures. Enter a dilution of 1:12 for A3 against 1:4 on page 2. Choose **Propose set-up**. Inspect **What was sent**, **Please check**, file names, page, slide and sheet numbers. Check the difference reported for A3. Read back the saved panel and wells after **Accept all**, compare with the 21-field key, then **Undo**. Record any open fields separately from wrong values. |

The key counts editable attributes of individual wells and beads, plus the panel unit. It excludes automatically assigned replicate numbers and bead size. Each picture-only dilution counts once. The same interface checks run in `dev/tests/web/test_document_walk.py` with a scripted outside response so that Linux tests require no live service.

## Repeat the ten original cases

* `walk` covers Start, Plate, Gates, Signals, Curves, Results and the 20 downloads. Inspect the workbook, ZIP, CSV and rendered report evidence. `folders` maps a temporary drive to its simulated home, opens all three plates, drops files, deletes sessions and reopens after a restart. It removes the drive mapping on exit.
* `desktop` must report 94 verified resources, a stub turn and two-plot check, one bundled PDF read with text, table and rendered page, three matching concentrations and a final PASS. `controls` checks Open, Quit, window close and a second bundled launch with the control window hidden.
* `units` collects all non-browser tests, including static checks against the shipped web files. Check the collection and combined log under `out/units`. Each parallel group gets separate temporary data. Require every collected test to pass.
* `outside`, `suggestions` and `scripted` exercise request approval, navigation and a reproducible conversation. `conversation` uses the local model to check address forms, set up a plate from raw events, verify units, review earlier values and request two plots. `model` compares all four displayed summaries with the saved 92-case check in `out/model/result.json`. Check request failures and report model performance separately from completion.

The hidden-window run captures browser handoffs. The visible controls, default browser, installation and first-opening warnings require separate desktop checks.
