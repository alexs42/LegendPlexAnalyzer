# Building LegendPlex Analyzer

From `S` on x86-64 Linux, run

```sh
bash packaging/build.sh dev x3
```

The first argument is the application folder. The second is a file-safe release label, such as `1.2.0` or `x3`. Use a new label for each release. The command replaces files with matching names in the sibling `releases` directory only after the build and checks succeed. It also refreshes `SOURCES.md`, `LINUX-SELFTEST.txt` and `REPORT.md` in this folder. Changing the label leaves the application's own internal version unchanged. The label is recorded in `VERSION.txt`. The Mac version uses the numeric parts of the label.

Use an ordinary user account. This build ran with Bash, GNU tar, zstd, unzip, librsvg 2, Cairo and system Python 3.12 with packaging, pip, setuptools and wheel. The Linux Tk test uses the existing display if DISPLAY is set. On headless hosts, the same server, access-code and instance tests run without the window. Allow several GB of free space. The first run needs the internet and can take several minutes while Zig builds its tools. Scratch files stay under `.tmp` and downloads and compiler caches under `.cache`. Both folders are disposable between runs. Do not include them when sharing the packaging sources.

## Inputs and checks

* `downloads.json` pins the artifact URLs and hashes. The initial resolution used the five constraints in `scientific-pins.txt`. Rebuilds use the full lock. The upstream CPython 3.12.16 checksum file is pinned too. The archives named `install_only` supply the runtimes. The matching full distributions provide additional licence files. The Mac build licence set covers both architectures.
* PyPI has no FlowIO 1.4.0 wheel. The build verifies its source archive, runs the setuptools backend without network access, then sends that pure Python wheel and the locked wheel URLs through pip download for each target. The build checks Python and dependency requirements against target-specific markers. Windows includes colorama. Linux test wheels are separate. All packages are unpacked. Runtime-only bundles omit pip, virtual environment tools, test directories and debugging symbols. There is no first-run bootstrap.
* The same application code and resources go into the Linux test and the desktop builds. The staged copy changes terminal help text, removes example service addresses and adds an empty OpenRouter address field. For this optional provider, paste its official HTTPS API base URL in Assistant settings and save it before selecting a model. The provider checks the vendor host and API path before it can use a key. No model service is needed for the tests. No user configuration is read by the tests.
* On dependency changes, review the pins in `downloads.json` against the new project metadata and PyPI wheel hashes. The build deliberately fails for unsatisfied requirements, an unrecognised service adapter, invalid binaries or a changed demo result. Check intentional analysis changes independently before updating `EXPECTED` in `selftest.py`. The three references came from snap17's demonstration plate with its default seed, via the complete analysis API. Each must still be quantifiable.
* The icons are rendered from `web/favicon.svg`. Zig compiles the two native Mac entry points and uses MinGW-w64 for the two Windows GUI programs. Setup checks the appended ZIP's SHA-256, calls Windows 11's system tar in a new per-user version folder and creates a Start menu shortcut. It refuses to overwrite a version folder. There is no auto-updater or registered uninstaller.
* Each ZIP's top-level `MANIFEST.json` lists every other member with SHA-256, length and Unix mode. It covers links by hashing the target string. The verifier checks the original input manifest against the archived copy, reads each entry back, scans decompressed data, checks native file formats and validates Mach-O signed code pages. These integrity checks cannot attest to publisher identity or predict Gatekeeper approval.

The build checks the three binding licences, all 16 native PDFium notices, the defusedxml text, both Pillow notice sets and the native PDFium binary for the target architecture. The [source inventory](SOURCES.md#design-document-readers) identifies the companion notices. Keep the locked wheels in `.cache` to repeat the archive checks.

To repeat the archive checks from `S` with the new release label, use

```sh
python3 -B packaging/verify.py releases/LegendPlex-Analyzer-x3-*.zip
(cd releases && sha256sum -c LegendPlex-Analyzer-x3-SHA256SUMS.txt)
```

## Native acceptance tests for the owner

Repeat the [Windows Edge walk](WINDOWS-CHECK.md) on the extracted portable archive after each build. The build also checks every application resource against the bundle or an explicit exclusion in `bundle.py` with a reason. The self-test verifies the resource hashes and reads the bundled design PDF through the attachment service, checks the resulting text, table and picture and runs an Assistant turn and a model-check case with a local stub.

Use a fresh standard user account and an actual downloaded copy. Follow the [lab guide](INSTALL-GUIDE.md) first. Test the Windows portable ZIP and installer separately. On each Mac, open the correct architecture in Finder. Confirm one control window and the lab mark. Open the browser twice, start the app again and confirm the same server port. Try a demonstration plate, close the control window, reopen and check the saved session. Test Quit too. Check that the application folder is unchanged. If security policy blocks a copy, record the message and contact IT. Leave protections enabled.

Run the self-test with the app closed. Only the owner needs a command line. It starts a separate loopback server on a free port, uses temporary settings and sessions, checks imports and Tk, spends and replays an access code, analyses 96 simulated wells, compares three adjusted concentrations and stops. The app waits for pending autosaves, which can add about 30 seconds. Exit status 0 and a final PASS indicate success. Status 1 means failure. Check `launcher.log` next to `selftest.txt`. If the OS blocks startup, the report may still be from a previous run. Check the modification time.

**Windows PowerShell**. In the extracted folder containing the application executable, run

```powershell
$check = Start-Process -FilePath ".\LegendPlex Analyzer.exe" -ArgumentList "--selftest" -Wait -PassThru
$check.ExitCode
Get-Content "$env:LOCALAPPDATA\legendplex-analyzer\selftest.txt"
```

For the installed x3 copy, the executable is under `%LOCALAPPDATA%\Programs\LPA-x3\LegendPlex Analyzer`.

**macOS Terminal**. With the app in Applications, run

```sh
"/Applications/LegendPlex Analyzer.app/Contents/MacOS/LegendPlex" --selftest
echo "$?"
cat "$HOME/Library/Application Support/LegendPlex Analyzer/selftest.txt"
```

Repeat on Intel and Apple Silicon. Record the operating system, architecture, label, exit code and report. Native tests remain necessary even after a Linux pass.
