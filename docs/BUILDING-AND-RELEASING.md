# Building and releasing

This guide is for the maintainer who prepares a release of LegendPlex Analyzer for the Stanic Lab. It covers the release process for Windows 11 x64 and for Apple Silicon and Intel Macs: testing the source, building the desktop distributions, checking them on each platform, and adding a panel to the library. The build runs on x86-64 Linux. Each desktop distribution contains a Python runtime, the local server, the browser files, the analysis libraries and a small launcher. During the build, a Linux test copy exercises the bundled program.

## Prepare the release

This section describes what must be in place before a build: the layout of the working copy, the version and the release label, and a passing run of the source tests. The tests are run from the source because the build only packages what it is given.

Use a clean working copy. The commands below assume sibling directories `app/` and `packaging/`. The first contains `pyproject.toml`, `README.md`, `LICENSE.md`, `legendplex_analyzer/` and `tests/`. The second contains `build.sh`, `downloads.json`, `native/` and `windows/`. Substitute the application directory as needed. Run packaging commands from the parent directory.

Check `version` in `app/pyproject.toml` and `__version__` in `app/legendplex_analyzer/__init__.py`. Both read `0.1.0`. Choose a release label that corresponds to this version and has not been used for an earlier build. The label controls the file names, the Windows install directory and `VERSION.txt`. It leaves the two internal versions unchanged. For the version in the Mac property list, the build takes the first three groups of digits of the label as integers, or 1 if the label contains no digits. A label consists of 1–40 letters, digits, dots, underscores, plus signs or hyphens, must start with an ASCII letter or digit, and cannot end in a dot.

### Run the source tests

Use a separate development environment for the tests, because the start scripts install only the runtime dependencies. The test extras install pytest, Playwright, which drives the browser, and the libraries that write the test documents. From a writable copy on Linux, run the following.

```sh
python3 -m venv .test-env
. .test-env/bin/activate
export PYTHONDONTWRITEBYTECODE=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
(cd app && python -m pip install '.[test]')
python -m playwright install chromium
(cd app && python -m pytest -ra)
```

To run only the test modules at the top level of `tests/`, run `python -m pytest -ra --ignore=tests/web tests` from `app/`. To complete the set of tests that need no browser, also run `python -m pytest -ra tests/web/test_web_static.py`. To repeat the browser checks, use `python -m pytest -ra tests/web`. Inspect the skipped tests, especially when Chromium is missing. Use an isolated test account and temporary storage. The source suite uses simulated inputs, scripted replies and test services. No live language model is required.

| Test modules under `tests/` | Coverage |
|---|---|
| `test_engine_files*`, `test_engine_release` | The tests read measurement files, channel metadata, layouts, panels, certificates and numeric formats. They check file summaries, panel selection and rejected entries. |
| `test_acquisition`, `test_engine_gating`, `test_engine_random_panels`, `test_engine_consistency` and `test_engine_warnings` | A gate is a selection boundary for measured particles. These tests check membership, bead identity, disturbances during measurement, refitting, warnings and withholding across simulated designs and instruments. |
| `test_engine_curves`, `test_engine_analysis` and `test_result_state` | The tests check calibration fits against numerical references, reported ranges, concentrations, replicate combinations and changes after undo. |
| `test_engine_session`, `test_server_*` and `test_document_routes` | The tests check saved decisions and history, event data transport, server operations, access restrictions, document isolation and removal. |
| `test_export_*` and `test_figures` | The tests check workbook sheets and cells, results tables, withheld values, self-contained reports, figure types and display modes. |
| `test_assistant_*` and `test_checked_entries` | The tests cover provider adapters, task formats, model checks, untrusted replies, document extraction, quantity parsing and proposed form entries. |
| `test_design_*` and `design_grammar.py` | Generated designs test table interpretation, source evidence, conflicts and values left open when readings disagree. |
| `test_agreement`, `test_interaction_paths`, `test_message_confirmation`, `test_pending_safety` and `test_routine_conversation` | The tests exercise corrections, earlier values, ordinary questions, explicit decisions, stale controls and replay. |
| `test_numeric_identifiers`, `test_outside_safety` and `test_request_confirmation` | The tests distinguish identifiers from measurements and compare approved requests with input received at simulated destinations. |
| `web/test_web_static.py`, `web/test_browser_regressions.py`, `web/test_interface_walk.py` and `web/test_document_walk.py` | Static checks inspect shipped assets. Browser checks exercise controls, calculations, file handling, review, the Assistant and downloads. |

The Stanic Lab verification record reports 1,196 passing automated tests, including 1,161 non-browser tests also passed in the packaged application. For each build, record the number of tests actually collected, the failures and the skips. If the number of collected tests differs from these figures, check which modules were selected.

### Inspect the interface walk

Run `python -m pytest -ra -s tests/web/test_interface_walk.py::test_interface_walk` from `app/` for the main walk. The fixture creates an isolated home, settings and sessions. It starts the real service with `--no-browser --port 8771` and follows the printed one-use link in headless Chromium. The shared driver in `web/interface_walk.py` records control labels, actions, errors and saved downloads.

Check the navigation from the Start page through the steps Plate, Gates, Signals, Curves and Results. The walk exercises folder browsing, form edits, undo and redo, plot interaction, the links of the guidance line and all 18 buttons in the Export dialogue. Examine the downloaded data and the rendered report. Run the full module to repeat the walk for dropped files, reopened and deleted sessions, the approval of outside requests and scripted Assistant tasks. Run the document walk for mixed attachments and refused files. Investigate page errors, console errors, failed requests and error responses even if a visible page looks correct.

## Build the desktop distributions

This section describes the build itself: what it needs, the commands that run it, the stages it passes through, and how to read the self-test that every build runs. One command produces the three ZIP files, the Windows Setup program, the installation guide and the checksum file.

The build needs an ordinary user account, several gigabytes of working space, and the tools Bash, GNU tar, zstd, unzip, librsvg 2, Cairo and system Python 3.12 with `packaging`, `pip`, `setuptools` and `wheel`. The first build needs download access. Set `DISPLAY` to a usable display for the Linux window tests. Without a display the build can proceed, but it skips the tests of the window controls.

```sh
bash packaging/build.sh app 0.1.0
python3 -B packaging/verify.py releases/LegendPlex-Analyzer-0.1.0-*.zip
(cd releases && sha256sum -c LegendPlex-Analyzer-0.1.0-SHA256SUMS.txt)
```

The wrapper script `build.sh` sets an isolated home and caches, clears application and provider overrides, runs `test_resources.py` and starts `build.py` under a file lock. Keep `packaging/.cache` for repeat archive checks. Exclude it and `packaging/.tmp` from distribution.

| Stage | What to check |
|---|---|
| Downloads | `fetch.py` reads target lists, URLs and SHA-256 hashes from `downloads.json`. The inputs are standalone CPython 3.12.16 runtimes for the three targets and Linux, two full archives for licence texts, the upstream checksum file, Zig 0.14.1, FlowIO 1.4.0 source and target wheels. A wheel is a Python package archive. |
| Dependency resolution | FlowIO builds as a pure Python wheel offline. The remaining wheels use locked URLs, hashes, target platform tags and the CPython 3.12 binary interface. `bundle.check_deps` evaluates each distribution’s Python and dependency requirements under target-specific conditions. Refresh the full lock when requirements change. `scientific-pins.txt` alone cannot reproduce a build. |
| Native programs | `icons.py` renders the application icon. Zig compiles both Mac launchers and the Windows launcher and Setup. The installer appends the verified Windows ZIP to its executable and checks the payload hash. |
| Desktop contents | `bundle.py` stages code, resources, notices, unpacked libraries, launcher, self-test and design PDF. Desktop edits change terminal instructions, remove example service addresses and require the official OpenRouter base address as input. The source tree remains separate. |
| Archive checks | `verify.py` reads back each archive, compares the input manifest, member set, lengths, SHA-256 hashes, file modes and link targets, scans for private material and checks notices and executable formats. `binary.py` checks native code including existing Mac signature pages. Unsigned Intel members can pass. |
| Publication | After build checks, files move into `releases/` and matching names are replaced. Expect three ZIP files, Windows Setup, the installation guide and a checksum file. Inspect `packaging/SOURCES.md`, `LINUX-SELFTEST.txt` and `REPORT.md`. |

The desktop distribution also includes the repository front page, the licence, the installation guide and the seven guides with their index and illustrations. The documentation is separate from the resources of the Python package.

### Apply the completeness rule

`bundle.source_files` checks every non-Python file in the import package, even outside selected directories. Each such file must either be selected for the bundle or be listed, by its exact relative path and with a nonempty reason, in `DATA_EXCLUSIONS`. At present the exclusion map is empty. A symbolic link in the application package fails the check. Remove build debris such as bytecode before packaging. A new Python module outside the selected subtrees needs a selection rule too.

Keep package data in `pyproject.toml` and the desktop selection in sync. The latter includes browser assets, export fonts, prompt Markdown, panel YAML, the Assistant vocabulary and provider recommendations. `desktop/resources.json` records hashes of the staged non-Python files. `MANIFEST.json` covers every other archive member relative to the top-level directory. Keep the bundled licence files and individual document-reader notices. The verifier compares individual required texts.

### Interpret the built-in self-test

The Linux test build uses a path with spaces and a temporary home. `test_launcher.py` checks the service, one-use access, invalid requests, port fallback, a second launch, error handling and available window controls. The separate `--selftest` option uses temporary settings and sessions, clears the OpenRouter key and starts a loopback service on a free port.

The self-test imports installed distributions and application modules, checks the window toolkit, checks that the Assistant starts disabled and verifies resource hashes and readability. It exercises a conversation and one illustrated check with a stub provider. It exchanges a code, requires rejection of a replay, checks service health and reads the supplied PDF through the attachment service. The expected page has “Sample dilutions”, a table containing A3 and 12, and a nonblank PNG image.

The demonstration analysis must contain 96 wells, 13 analytes and complete intervals. The following results must have the status `quantifiable` and agree within 0.1% relative tolerance. The values are concentrations adjusted for dilution.

| Well | Bead | Expected adjusted concentration (pg/mL) |
|---|---|---:|
| A3 | B6 | 1651.92620136 |
| C6 | B4 | 4451.80525370 |
| G11 | B2 | 384.21730096 |

Investigate a changed calculation independently before revising `EXPECTED`. Require exit code 0 and a fresh `selftest.txt` ending in `PASS`. On failure inspect `launcher.log` beside the report. If the operating system blocks the launch, the report of an earlier run can remain in place, so check the time of the report.

## Run the Windows check

This section describes the acceptance test of the portable Windows distribution, which drives the packaged application through its interface in the Edge browser, and the manual check of the visible desktop. It is run on Windows after every build, because a build on Linux cannot exercise the Windows programs.

Use an isolated Windows 11 x64 account with Edge and Python 3.14 for the driver. The extracted runtime supplies the application and the non-browser test interpreter. Use simulated files throughout. The complete staging recipe, including pinned writer wheels and fixture generation, is in `packaging/WINDOWS-CHECK.md`.

1. On Linux use the analysis environment with test extras and `colorama`. Download the six Windows or universal test writer wheels specified in the recipe. Run `python -B packaging/windows/prepare.py app rigtests wheels`. The resulting `units.zip` contains the test modules and isolated test dependencies. The writer wheels serve only the tests. The application uses the document readers in its own bundle.
2. Run `PYTHONPATH=app python -B app/tests/web/design_files.py documents` with matching PDFium and Pillow versions. Generate the simulator’s `demo`, `single` and `mix4` designs under `plates/demo plate`, `plates/single kit` and `plates/mix of four` using `simulate.make_plate`. Preserve the layouts and panels.
3. Under `%TEMP%\lpa-win` put the contents of `rigtests` in `tests` and place `documents`, including `linux.json`, and `plates` beside it. Verify the portable ZIP hash, extract a fresh `LegendPlex Analyzer` directory there and compare all files to `MANIFEST.json`. Check `VERSION.txt`.
4. In PowerShell run the driver below. Without a file `tests\select.txt`, all 15 cases run. To run a subset, put the case names, each once and separated by spaces, in that file in UTF-8. The three live cases require a local vision service at `http://127.0.0.1:18010/v1` supporting model listing, chat completions and four images per request.

```powershell
Set-Location "$env:TEMP\lpa-win"
py -3.14 -m pip install --target pw playwright
New-Item -ItemType Directory -Force out | Out-Null
py -3.14 -X utf8 -u tests\run_all.py > out\run.log 2> out\run.err
$LASTEXITCODE
Get-Content out\summary.json
```

| Cases | Acceptance evidence |
|---|---|
| `walk`, `folders` | Inspect the 20 downloads across the walk, drive browsing, file drops, deletion and a saved session after service restart. |
| `desktop`, `controls`, `units` | Require the self-test, hidden window and second-launch tests, and all collected non-browser tests. Check the combined pytest log. |
| `outside`, `suggestions`, `scripted` | Inspect approval before delivery to a local recorder, navigation and reproducible setup from measurements alone. |
| `readers`, `tables`, `refusals`, `document_preview` | Compare the 11 document readings and refusals with Linux. Check local table proposals, replacement, undo, the four preview images and exact agreement with the approved request. |
| `documents`, `conversation`, `model` | These live cases run sequentially. Check mixed design entries against the 21-field key, corrections and plots, and the four displayed model summaries against 92 scored evaluations. Separate fields left open from incorrect values. Record model performance separately from test completion. |

Check the current build label, selected cases, exit code, case files, screenshots, `walk.json` traces and both logs. Keep test traces private. Report any unrun live cases explicitly.

### Check the visible desktop

Test both the portable ZIP and Setup under an ordinary account. With the application closed, run the command below from the folder containing the executable. Check the report time and final line.

```powershell
$check = Start-Process -FilePath ".\LegendPlex Analyzer.exe" -ArgumentList "--selftest" -Wait -PassThru
$check.ExitCode
Get-Content "$env:LOCALAPPDATA\legendplex-analyzer\selftest.txt"
```

## Run the outstanding Mac tests

This section describes the checks that can only be made on Mac hardware. The native self-test has not yet been run on a real Apple Silicon Mac or a real Intel Mac, and both runs are required before a release is shared. Install the matching downloaded ZIP on each system. Quit the application before running the following in Terminal.

```sh
"/Applications/LegendPlex Analyzer.app/Contents/MacOS/LegendPlex" --selftest
echo "$?"
cat "$HOME/Library/Application Support/LegendPlex Analyzer/selftest.txt"
```

On each platform follow [Installation and administration](INSTALLATION-AND-ADMINISTRATION.md) for first opening. Record the operating system, processor, label, any warning, exit code and fresh report. Verify one visible control window with the lab mark, two browser openings, a second launch on the same port, the demonstration plate, window close, reopening the saved session and **Quit**. Check that the application folder remains unchanged. Record institutional blocks and contact IT.

## Add a library panel

This section describes how to add the description of a kit to the panel library that the application offers on the Panel tab of the Plate step. A library panel is a data file, so adding one needs no change to the program, but it does change the list of bundled resources.

A panel maps bead codes to analytes, the substances measured by the assay. Add a uniquely named UTF-8 `.yaml` file directly under `app/legendplex_analyzer/panels/`. Use a verified bead map, a descriptive panel name, species, catalogue information and source records. Keep lot-specific top concentrations unconfirmed. The following fragment illustrates the file structure with two simulated bead entries.

```yaml
name: "Demonstration subset"
unit: pg/mL
standards: {levels: 8, step: 4}
top_confirmed: false
beads:
  - {id: A4, size: A, analyte: "IL-2", top: 10000}
  - {id: B2, size: B, analyte: "IFN-γ", top: 10000}
```

Check the field rules in the [technical reference](TECHNICAL-REFERENCE.md). The library loader skips unreadable or invalid files without a message, so validate a new file directly. From `app/` replace the sample file name in the check below with the new file name.

```sh
python - <<'PY'
from legendplex_analyzer.engine import panels
path = panels.LIBRARY_DIR / "panel_name.yaml"
panel = panels.read_panel(path)
assert panels.usable(panel)
assert any(p["file"] == path.name for p in panels.load_library())
print(panel["name"], panels.classes(panel))
PY
```

In the application, choose the new panel on the Panel tab (mode **From the library**) and check the order of the beads, their identities, the unit and the standard series. Add a test for the mapping, and run the test suite and the packaged self-test again. Each new panel adds one resource file. Update the literal count of 94 in `packaging/windows/run_all.py` and the report text in `packaging/build.py` so that both agree with the verified resource inventory.

## Release checklist

This section lists what must be true before a release is shared. The checks below apply to each intended platform.

The internal versions and the release label must correspond. Record the results and skips of the source tests, build from a clean package, verify the checksums of all archives and of the installer, and retain the dependency, licence and test records. Before sharing, complete three native checks.

1. **Windows 11 x64** requires the portable Edge check, Setup and portable first opening, the self-test and visible desktop checks.
2. **Apple Silicon** requires the matching downloaded application, first opening, native self-test and visible desktop checks.
3. **Intel Mac** requires the Intel download and the same checks on Intel hardware.

Distribute the matching application files, checksums, installation guide and documentation together. Keep internal configuration, credentials, test outputs and session data out of the distribution.
