# Installation and administration

The Stanic Lab supplies LegendPlex Analyzer for internal research use. This guide is for the person who installs the application on the laboratory's computers and looks after it: where it is installed, where its files are kept, how they are backed up, how the application is updated and removed, and how the optional Assistant is configured. No programming knowledge is needed for the installation of the desktop application. A few administrative tasks use a terminal, the text window of the operating system in which commands are typed; these tasks are marked as such.

The application analyses one plate at a time. It has two parts that run on the same computer. A local **service** does the calculations and saves the work, and a web browser displays the controls and results. A **session** is the saved analysis of a plate, including the choices that produced the results. The optional **Assistant** is a side panel that connects to a language model.

## 1. Requirements

Choose the distribution that matches the computer. A desktop distribution is a ready-made copy of the application for Windows or macOS. The source files are the application as a folder of program files, which needs the programming language Python to be installed separately.

| Computer | Distribution | Requirements |
|---|---|---|
| Windows 11 with a 64-bit Intel or AMD processor | Use `Windows-x64-Setup.exe` for a Start menu entry or `Windows-x64.zip` for a portable folder. | Setup needs write access to the account’s local Programs folder and uses Windows system `tar.exe` to unpack the application. |
| Mac with an Apple chip | Use `macOS-Apple-Silicon.zip`. | Use macOS 12.3 or later. Check **Chip** in **Apple menu → About This Mac**. |
| Intel Mac | Use `macOS-Intel.zip`. | Use macOS 12.3 or later. Check **Processor** in **About This Mac**. |
| Windows, macOS, Linux or Windows Subsystem for Linux (WSL) with source files | Keep the complete application folder, including `pyproject.toml`. | Supply Python 3.10 or later with `venv` and `pip`. Allow package downloads on first use and when requirements change. |

The names in the table are the endings of the file names. Each file name also carries the release label, which identifies the release; check the label before opening a download. The desktop distributions include Python and the required packages, so no separate Python installation is needed. Plate analysis works without an internet connection.

Every installation needs three things on the computer: a web browser with JavaScript switched on, access to the raw measurement files of the plates, and a private folder in which the account can write its sessions. The Assistant is optional and starts disabled in a fresh configuration.

## 2. Install

### 2.1 Verify the copy

Use a copy confirmed by the Stanic Lab. Before opening a download, compare its SHA-256 checksum with the corresponding line in the trusted release file `SHA256SUMS.txt`. A checksum is a fingerprint of the contents of a file. A matching checksum helps verify the download against the trusted copy. To compute it, open PowerShell on Windows and use `Get-FileHash -Algorithm SHA256 "FILE"`. On a Mac, open Terminal and use `shasum -a 256 "FILE"`. Replace `FILE` with the path of the download.

Stop if the checksums differ, if the source of the copy is unknown, if a warning mentions damage or malware, or if the institution blocks the application. Contact laboratory IT and leave the security protections of the computer enabled.

### 2.2 Install the desktop application and handle the first opening

The desktop distributions carry no verified publisher, so Windows and macOS may warn when the application is opened for the first time. The table gives the procedure for a verified copy on each platform. SmartScreen and Gatekeeper are the parts of Windows and macOS that show these warnings.

| Platform | Procedure for a verified copy |
|---|---|
| Windows Setup | Double-click Setup, check the destination and confirm installation for the current account. Open **LegendPlex Analyzer** from Start. Setup checks the embedded archive and creates `%LOCALAPPDATA%\Programs\LPA-<label>\LegendPlex Analyzer`. |
| Windows portable | Right-click the ZIP and choose **Extract All**. Open the extracted **LegendPlex Analyzer** folder and double-click `LegendPlex Analyzer.exe`. Keep the executable with the rest of the folder. Sessions still use the account’s storage. |
| Windows first opening | If SmartScreen reports “Windows protected your PC” for an unrecognised application, select **More info**, verify the file name and choose **Run anyway** only for the verified lab copy where policy permits. |
| macOS installation | Double-click the matching ZIP. Move `LegendPlex Analyzer.app` into **Applications** and double-click the application there. |
| macOS first opening | If Gatekeeper cannot verify the developer or check the application, choose **Done** or **Cancel**. Within an hour open **System Settings → Privacy & Security**, or **System Preferences → Security & Privacy → General** on Monterey. Locate the application, choose **Open Anyway**, authenticate if prompted and confirm **Open** or **Open Anyway**. |

### 2.3 Install from source

This section applies only to a computer that runs the application from its source files. It needs a terminal.

The source edition has no installer. It is started with a start script, `run.sh` or `run.bat`, which prepares what it needs at the first start. The script creates a **virtual environment**, a separate Python installation that holds the libraries of this project separately from the other Python installations on the computer. To place the environment somewhere other than the default, set the environment variable `LEGENDPLEX_ANALYZER_VENV` to a dedicated writable directory before starting. An environment variable is a named setting of the operating system that programs read when they start.

| Script | Interpreter search and default environment |
|---|---|
| `run.sh` | The script tries `python3.13`, `python3.12`, `python3.11`, `python3.10`, `python3` and `python` in order, then the existing environment. The default is `~/.venvs/legendplex-analyzer`. |
| `run.bat` | The script tries `py -3` and then `python`. The default is `%LOCALAPPDATA%\legendplex-analyzer\venv`. Make Python available on the command search path (`PATH`). |

Both scripts check that the Python version is at least the minimum, switch off the writing of bytecode files, and set the thread counts of the numerical libraries OpenMP, OpenBLAS and MKL to one. They then run the preparation program, `legendplex_analyzer/server/bootstrap.py`. This program checks the interpreter of an existing environment, or creates an environment with `python -m venv`. It reads the list of required packages, the runtime dependencies, from `pyproject.toml`. It keeps a short fingerprint (a hash) of the sorted requirements in the file `.legendplex-analyzer-requirements`. When the fingerprint of the present requirements differs from the recorded one, the program runs `pip install` to download and install the packages, and it records the new fingerprint when the installation succeeds. When the fingerprint is unchanged, the installation is skipped, even if a package has since disappeared from the environment.

Finally the script adds the source folder to `PYTHONPATH`, the list of folders in which Python looks for programs, and runs the Python of the environment with `-m legendplex_analyzer`. Because the application runs directly from the source folder, a change to the application files takes effect at the next start.

To inspect the preparation without installing any package, run the following command with a suitable Python interpreter. Add `--venv PATH` or `--pyproject FILE` to inspect other paths. The option `--quiet` of the preparation program reduces the output of the installer.

```sh
python legendplex_analyzer/server/bootstrap.py --check
```

## 3. First start

### 3.1 Start and stop the desktop application

The desktop application opens a small control window. Keep this window open while working. When it shows **Running**, the browser should open with the Start page. Choose **Open the demonstration plate** to check that the simulated plate loads, and wait for the analysis to finish. Use **Open in browser** for another browser tab. If the application is started a second time under the same account, the second start normally asks the copy that is already running to open a page.

Closing a browser tab leaves the service running. To stop the application, choose **Quit** or close the control window, and wait for saving to finish before shutting down the computer or moving files. To check that work is saved, start the application again and open the demonstration session from the list of recent sessions.

### 3.2 Start and stop from source

Open a terminal in the application folder. On macOS, Linux or WSL run `bash run.sh`, or `./run.sh` if the file has execute permission. In Windows Command Prompt run `run.bat`; double-clicking the batch file also starts the service. Keep the terminal open while working. Under WSL the script tries to open the Windows browser. To stop the service, wait for saving to finish and press **Ctrl+C** in the terminal.

### 3.3 How the browser page gains access

The service listens only on `127.0.0.1`, the loopback address, which is the address by which a computer reaches itself. Only connections from the same computer reach the service. This protection matters because an authorised page can browse local folders, read measurements, change sessions and delete saved work. Keep each user account private. The service provides no separate laboratory accounts and no mode for sharing over a network.

A page is authorised in four steps.

1. The launcher opens an address ending in `/#code=…`. In the source edition the terminal also prints the address. The final part of the address, the fragment, carries a code that works once. Keep the whole address private.
2. The page removes the fragment from the browser history and exchanges the code with the service (the request `POST /api/access`). The service marks the code as used and returns a **token**, a random credential that is valid until the service is stopped.
3. The page holds the token in memory and, when available, in the storage of the browser tab (`sessionStorage`, under the name `lpa-token`). Reloading that tab can therefore reuse the token. After this exchange, requests to the protected API, including downloads and event streams, carry the token in the header `X-LPA-Token`. These requests go to the application programming interface (API) of the service, the set of addresses through which the page asks the service to do something. Restarting the service invalidates the token.
4. For another page, choose **Open in browser**, or press **Enter** in the source terminal and open the new address that it prints. A bookmark cannot supply fresh access.

The service also checks the host name and port of every request, accepts only loopback HTTP origins when a request names its origin, and refuses access from pages of other origins. These restrictions concern incoming connections. They place no restriction on the outgoing connections that are chosen for the Assistant.

## 4. Where things are stored

The application keeps its files in three places: the sessions, the settings, and, for the desktop application, a few files of the launcher. In the paths below, `~` means the home directory of the account. On Windows, a name between percent signs is a variable that File Explorer understands when it is typed into the address bar. The directory of a session is named with an identifier that the service assigns; this identifier is distinct from the plate name shown on screen.

| Purpose | Windows | macOS | Linux and WSL |
|---|---|---|---|
| Sessions | `%USERPROFILE%\LegendPlexAnalyzer\sessions` | `~/LegendPlexAnalyzer/sessions` | `~/LegendPlexAnalyzer/sessions` |
| Settings | `%APPDATA%\legendplex-analyzer` | `~/.config/legendplex-analyzer` | `~/.config/legendplex-analyzer` |
| Desktop launcher files | `%LOCALAPPDATA%\legendplex-analyzer` | `~/Library/Application Support/LegendPlex Analyzer` | The source scripts use the terminal. |

The settings directory can be moved with the environment variable `LEGENDPLEX_ANALYZER_CONFIG`. Without it, Windows uses the roaming application data folder shown in the table, and other systems use `$XDG_CONFIG_HOME/legendplex-analyzer` if that variable is defined.

The sessions directory is chosen when the service starts, by the first of the following that applies.

1. The source option `--sessions FOLDER` takes priority.
2. The environment variable `LEGENDPLEX_ANALYZER_SESSIONS` selects a directory for the process.
3. The top-level setting `sessions_dir` in `config.yaml` selects a directory for the account.
4. The home-directory default applies otherwise.

### 4.1 What each location holds

The table lists what is kept in each location and what follows for a backup.

| Location | Contents and consequences |
|---|---|
| `sessions/<id>/session.json` | The service saves the current state, decisions, undo and redo history, raw file fingerprints, Assistant log and server information. A background writer combines closely spaced saves and replaces the file atomically. The measurements must be supplied separately. |
| `sessions/<id>/meta.json` | The recent list uses this summary of the name, folder, dates and counts. The Start page shows up to eight recent sessions. |
| `sessions/<id>/raw/` | Dropped files and generated demonstration files live here. Opening a folder by path leaves measurements at the original location. Preserve that folder separately. |
| `sessions/<id>/documents/<id>.json` | Each attached design has an extracted record with page text, tables and any encoded pictures. Keep original documents separately. Removing an attachment deletes the reading. Accepted entries and records already saved in the session can remain. |
| Settings directory | `config.yaml` can contain readable access keys. `model_check/` contains dated result files. `cache/openrouter_models.json` stores the retrieved model catalogue. |
| Launcher directory | `launcher.log` records startup errors. `instance.lock` and temporary open requests coordinate launches. `selftest.txt` holds the desktop test report after a self-test. |
| Browser storage | The theme and text size use `lpa-theme` and `lpa-text` in local storage. These preferences stay with the browser origin. |

Two points of this table decide what a backup must contain. First, a session file holds no raw events. When a plate was opened from a folder, the raw files stay in that folder and must be preserved there. The session directory holds the raw files dropped into the browser and the raw files generated for the demonstration plate. Second, the settings file can contain access keys in readable form and must be protected accordingly.

## 5. Backing up and restoring

### 5.1 Back up and restore a plate

1. Finish edits and exports and stop the service. Copy the whole sessions directory, each raw folder that a session refers to, the original design documents and any required exports to private storage. Back up the settings separately, with access restricted to the account. A downloaded results bundle alone cannot restore the measurements or the directory of attached documents.
2. To restore, put the saved directories back under the chosen sessions directory before restarting the service. Keep the directory names and the raw file names intact. Restore the raw files to their original paths when possible. Changing the sessions directory changes where the service looks for saved work. It does not rewrite the raw paths recorded in the sessions, including paths to `raw/`.
3. Reopen a recent session. When a session is loaded from disk, the application validates the current state and the states kept for undo and redo, and it verifies the recorded files against their SHA-256 checksums. If a file is missing or different, recover the original file, or begin a separate analysis from the folder as it is now. Switching back to a plate that is already loaded by the service can reuse what is in memory, so restart the service before testing a recovery from disk.
4. Verify the plate name, the assignments and the decisions before retiring the backup. Restore a settings file only to an authorised account. Where credentials must remain on the original computer, enter the keys again on the new one.

### 5.2 Recover a moved folder or an exported session

This task uses the developer console of the browser, a tool for administrators.

The Start page opens saved sessions by their identifier. It has no control for uploading a `session.json` file and no form for replacing the path of the raw files. For an administrative recovery, use the local API from an authorised tab of the application. The following JavaScript can be run in the developer console of the browser after the paths and the identifier have been checked. Use absolute paths that the service can see. On Windows, forward slashes in the path also avoid the need to escape backslashes in JavaScript.

```js
const restore = {source: "saved", id: "SESSION-ID", path: "/absolute/path/to/raw"};
const response = await fetch("/api/sessions?wait=1", {
  method: "POST",
  headers: {"Content-Type": "application/json",
            "X-LPA-Token": sessionStorage.getItem("lpa-token")},
  body: JSON.stringify(restore)
});
console.log(response.status, await response.json());
```

For a session file that stands alone, such as an exported session or the session file of a batch analysis, replace the first line with the following. This creates a new session on the service. Restoring a full session directory, as in section 5.1, preserves the readings of attached documents under the existing identifier.

```js
const restore = {source: "session_file",
  path: "/absolute/path/to/session.json", folder: "/absolute/path/to/raw"};
```

Run the recovery after a fresh start of the service, before the affected plate is opened. When the response reports that the session is ready, return to the Start page and reload the list of recent sessions. A response with status 409 means that the raw folder should be checked. A response with status 422 indicates a rejected session or missing verification information. Keep the response private, because it can include plate data.

## 6. Updating

Stop the application and back up the sessions, the measurements and the settings first. Then install a Setup file with the new label, replace the complete portable folder or Mac application, or unpack a complete source tree. Setup refuses to install into a version directory that already exists. Keep a known working copy until a demonstration plate and a restored session have both opened successfully in the new version.

A session file states its format, which is `legendplex-analyzer-session/3` in this version. The application refuses older formats and any other format identifier, and it checks the current state and each saved undo and redo state. There is no automatic conversion. If the format of a session is incompatible, preserve the original session and its exports, and open the raw folder as a new analysis. Enter the decisions again and verify them before comparing results. A compatible session whose automatic gates were placed by a different gating method can retain its stored gates, and a review item offers to place them again.

## 7. Removing

### 7.1 Uninstall the application

Stop the application before removing it.

| Installation | Removal after shutdown |
|---|---|
| Windows Setup | Delete the intended `%LOCALAPPDATA%\Programs\LPA-<label>` folder. Remove the Start shortcut if no installed copy remains. Setup registers no uninstaller. |
| Portable or Mac | Remove the complete extracted folder or move the application to Trash. |
| Source | Remove the source folder and its dedicated environment after checking for local inputs and results. Leave a shared environment intact. |

Uninstalling leaves the sessions and credentials in place, because they are stored separately. When an account is retired, apply the retention procedure of the laboratory to the storage locations of section 4, including the launcher files and the downloads folder of the browser.

### 7.2 Remove saved work

Use **Delete** beside a recent session only after checking the backup. Deletion removes the entire session directory, including any copies in `raw/` and the extracted documents. Original files that are stored elsewhere remain. With the application stopped, a backed-up session that does not appear in the recent list can also be removed by deleting the directory with its identifier; check `meta.json` first to be sure which plate it is. Remove settings, exported files, browser preferences and backups separately, according to the retention requirements of the laboratory.

## 8. The Assistant's settings

The Assistant sends requests to a language model. A **provider** is the connection method used to reach a model. The Assistant is described for its users in [Assistant and privacy](ASSISTANT-AND-PRIVACY.md); this section covers its configuration.

### 8.1 Configure the Assistant in the interface

Open a plate, choose **Assistant**, then **Set up a model** or **Settings of the Assistant**. Choose the **Model service** and check where the requests will go. A private address can still refer to another computer.

| Provider | Interface procedure |
|---|---|
| OpenAI-compatible server | Enter the server address. Include the protocol and any port or base path. Enter an access key if required. Save the address, then select a listed model or use the first offered model. The server must provide `/v1/models` and `/v1/chat/completions`. |
| OpenRouter | In the desktop application enter `https://openrouter.ai/api/v1` in **OpenRouter API address**. The desktop adapter checks this address. The source adapter supplies it automatically. Supply an access key or configure the environment variable below. Load the catalogue and choose a model. |
| Codex | Install the provider’s command-line program and sign in under the launching account. The provider uses the model and reasoning effort in its own settings. |
| Claude Code | Install the provider’s command-line program and sign in under the launching account. Choose a model alias from the list. |

Choose the thinking level separately for the conversation and for the checks of gates and curves, then choose **Save and switch on**. If **Load models** appears, inspect the request and approve it only for the intended destination. **Check this model** runs the model on simulated cases and can generate many paid requests. Check its results, and whether the model can read images, before using tasks that rely on pictures. Closing the panel hides it. Opening the panel again with a provider that is ready can enable the Assistant again.

Before the application sends a model request outside the network, it shows a preview. Review each preview, including images and free text. The replacement of names by codes can leave identifiers visible. **Send this** approves the request that is displayed. For the command-line providers, the approval covers the input given to the program. See [Assistant and privacy](ASSISTANT-AND-PRIVACY.md) for operational precautions.

### 8.2 Edit the settings file

The settings file is used for the limits, the coding of names, saved servers, location overrides, the paths of the command-line programs and the collection policy. This task needs a text editor.

Stop the service before editing `config.yaml`. The file is plain text in the UTF-8 encoding and uses YAML, a format in which nested settings are written by indentation. Preserve the other top-level keys of the file. The application fills in missing settings with their defaults. Write `"off"` with quotation marks, because YAML would otherwise read the word as a logical value and not as text. The following example shows the defaults of the source edition. In the desktop application, add `url: "https://openrouter.ai/api/v1"` under `openrouter` to use that service.

```yaml
assistant:
  enabled: false
  provider: openai_compatible
  names: plain
  limits:
    seconds_per_request: 300
    seconds_per_task: 900
    parallel: 4
    cost_per_task_usd: 0.25
  openai_compatible:
    url: ""
    model: auto
    api_key: ""
    api_key_origin: ""
    location: auto
    parallel: 4
    thinking: low
    chat_thinking: "off"
    saved: []
  openrouter:
    model: deepseek/deepseek-v4.1-flash-1214
    api_key: ""
    data_collection: deny
    parallel: 4
    thinking: low
    chat_thinking: "off"
  codex_cli:
    program: ""
    parallel: 2
    thinking: low
    chat_thinking: "off"
  claude_cli:
    program: ""
    model: sonnet
    parallel: 2
    thinking: low
    chat_thinking: "off"
```

In the tables below, a key is written as its path inside `assistant` unless stated otherwise. Each indented provider section has its own settings.

| Key | Default and effect |
|---|---|
| `enabled` | `false` disables ordinary model tasks. The panel can still handle supported local tables. |
| `provider` | `openai_compatible` selects the model server. Other values are `openrouter`, `codex_cli` and `claude_cli`. |
| `names` | `plain` permits names on the local network. `codes` requests replacement there too. Outside requests use codes regardless of this setting. |
| Provider `thinking` | `low` selects the requested effort for checks. Options are `"off"`, `low`, `high` and `max` (**Most**). The optional top-level `assistant.thinking` has no separate default and acts as a fallback only when the provider value is absent or empty. |
| Provider `chat_thinking` | `"off"` controls conversation and document requests. The same levels apply. Actual support depends on the provider. |
| Provider `parallel` | The default is 4 for either server and 2 for either command-line provider. The plate review uses the smaller of this value and `limits.parallel`, with at least one worker. |
| `limits.seconds_per_request` | `300` supplies the timeout for a model call, including calls in the model check. |
| `limits.seconds_per_task` | `900` sets a shared deadline checked between calls in an ordinary task. A call already running can finish later. |
| `limits.parallel` | `4` limits simultaneous workers in a whole-plate gate review. |
| `limits.cost_per_task_usd` | `0.25` is the threshold in US dollars for reported OpenRouter costs in an ordinary task. |

Use positive numbers for the limits and whole numbers for the worker counts. For the limits and worker counts above, a numeric zero selects the built-in value.

**The cost setting cannot cap a bill.** It works as follows. Each reply adds the usage that the provider reports to a running total. Before the next request, the application compares the total with the threshold and stops further work when the total has reached it. Requests that run at the same time, a single large request and charges that the provider does not report can therefore exceed the threshold. The separate model check does not use the task budget. The model prices shown in the menu are the input and output prices per million tokens, the units in which a provider meters text.

| Provider-specific key | Default and effect |
|---|---|
| `openai_compatible.url` | The empty string leaves the server unset. Without a scheme the application adds `http://`. The adapter appends `/v1` if needed. Use the service’s approved address. |
| `openai_compatible.model` | `auto` selects the first model returned. A model identifier selects a specific model. |
| `openai_compatible.api_key` and `api_key_origin` | Both start empty. A stored key is used only when its origin matches the scheme, lowercase host and numeric port, for example `http://localhost:8000`. Saving a key through the interface records this automatically. Changing origin without a new key clears the binding. |
| `openai_compatible.location` | `auto` checks the host. Localhost names and hosts resolving entirely to loopback, private, link-local or shared `100.64.0.0/10` addresses count as network destinations. An unresolved or public host counts as outside. `network` retains the address check. `outside` forces outside handling. |
| `openai_compatible.saved` | `[]` gives no shortcuts. Each list entry can supply `name` for the button, `url` for the address and `model` for the selection, which otherwise falls back to `auto`. |
| `openrouter.url` | The desktop address starts empty and accepts the official base address above. The source provider fixes the address internally. |
| `openrouter.model` | `deepseek/deepseek-v4.1-flash-1214` is the configured identifier. Check catalogue availability before use. The provider can reuse a saved catalogue until a refresh. |
| `openrouter.api_key` | The default is empty. `OPENROUTER_API_KEY` takes precedence over the file. |
| `openrouter.data_collection` | `deny` requests routing that denies collection. Only `allow` requests permission to collect. The adapter requires parameter support. |
| `codex_cli.program` and `claude_cli.program` | An empty value searches `PATH` for `codex` or `claude` respectively. An explicit executable path is accepted only through the file. The Codex provider ignores the model selector and effort controls. |
| `claude_cli.model` | `sonnet` is the default. The other listed aliases are `opus`, `haiku` and `fable`. |

### 8.3 Access keys

When the application writes the settings file, it replaces the file and asks the operating system to allow only its owner to read and write it (mode `0600`). Check the permissions of the account and who can read the backups. In the interface, a key field that is left blank leaves an existing key in place. To remove a key, clear its value in the file together with any origin binding, and remove any environment variable that supplies the key. The settings API also accepts `clear_api_key: true` in a provider section. In its responses, the fields `api_key_set`, `api_key_for` and `api_key_from_environment` describe the key without returning the secret.

## 9. Command line and unattended analysis

This section applies to the source edition and needs a terminal. The same analysis that the browser shows can be run without the browser, for example to repeat an analysis on another computer.

The source scripts pass their arguments to `python -m legendplex_analyzer`. Replace `./run.sh` with `run.bat` on Windows. An installation of the Python project also declares the command `legendplex-analyzer`. Use `--help` for the list of commands, and `serve --help`, `demo --help` or `run --help` for the options of one command.

```sh
./run.sh serve --no-browser --port 8800 --sessions "./saved"
./run.sh demo "./demo" --seed 1 --truth
./run.sh run "./demo" --out "./analysis" --bootstrap 1000
```

The first command runs until it is stopped. The next two commands create a simulated plate and analyse it. Use new output directories to avoid replacing earlier results.

| Command or option | Behaviour |
|---|---|
| `serve` | This is the default. `--port N` requests port 8765 by default. A busy port triggers a free port. `--no-browser` prints the address without opening it. `--sessions FOLDER` sets the save location. |
| `demo FOLDER` | The command writes simulated measurements, `layout.csv` and `panel.yaml`. `--design` selects `demo` (13 substances), `single` (one) or `mix4` (four). `--instrument` selects `log4`, `lin18`, `lin20` (default), `lin22` or `lin24`. |
| `demo` options | `--seed` sets the integer random seed, initially 1. `--clean` omits the planned defects. `--truth` adds known simulated values in `truth.csv`. |
| `run FOLDER` | The command imports the folder and computes full intervals. `--out` defaults to `FOLDER/results`. `--bootstrap` supplies the integer number of resampled fits per curve, initially 1,000. |
| `run --panel FILE` | A panel links bead codes to the substances measured. A named YAML or comma-separated values (CSV) file overrides automatic panel discovery. |
| `run --layout FILE` | A layout assigns roles and labels to wells. This option replaces the folder map with the supplied CSV or Excel (`.xlsx`) map after the panel step. |
| `run --edits FILE` | After the layout step the engine applies the listed changes in order. Supply one JSON object per UTF-8 line. Blank lines and lines beginning with `#` after trimming are skipped. |

An edits file can contain a line such as `{"type":"exclude_standard","well":"D2","bead":"all"}`. This line leaves the standard in well D2 out of the curve fitting for all beads. Verify the role of the well first. If a panel, layout or edits file that was named explicitly is rejected, the command ends with status 2 before it writes any result. Problems with files that were found automatically can instead appear as items in the analysis.

On success the command writes `analysis.json`, `review.json`, `session.json` and `results.csv`. It also attempts to write `results.xlsx`, and an error in writing the workbook is not reported, so check that a fresh workbook is present if one is required. Keep the command and its bootstrap count with the output: the session does not store a custom number of resampled fits, and the browser uses 1,000 when the session is reopened. The command can end with status 0 although review items are still open. The terminal lists the open items above the level of a note, and the guidance of each step. Inspect the complete review file before releasing results. See the [technical reference](TECHNICAL-REFERENCE.md) for the formats.

## 10. Troubleshooting

| Symptom | Likely cause | Remedy |
|---|---|---|
| Setup reports an existing folder. | The same label is installed or a partial extraction remains. | Quit the program, verify the path and move the existing release directory aside before retrying. |
| Setup fails or Start has no entry. | Extraction or shortcut creation failed. | Check the reported folder. If installation succeeded, open the stated executable. Otherwise obtain a verified portable ZIP or contact IT. |
| The desktop application cannot start. | Files were separated, the Mac architecture differs or the account cannot write launcher files. | Extract the complete matching copy. Check folder permissions and the reported `launcher.log` path. |
| The browser stays closed. | The default browser did not open or the service is still starting. | Wait for **Running**, then choose **Open in browser**. From source, open the full address printed in the terminal. |
| A page reports missing access or a spent address. | The launch changed, the code was used or tab storage was lost. | Request a new address. Use the actual port shown. Keep the control window or terminal open. |
| The source launcher cannot find Python. | Python is missing, below 3.10 or unavailable on `PATH`. | Install a suitable interpreter and reopen the terminal. Check `py -3 --version` or `python3 --version`. |
| Environment creation or package installation fails. | The environment is obsolete, `venv` is unavailable or a download failed. | Move the dedicated environment aside, install `python3-venv` on Debian or Ubuntu if needed, and check the package error and connection before restarting. |
| A plate does not appear or cannot be saved. | The account or sessions root changed, `meta.json` is absent, the list is full or the directory is unwritable. | Check the effective root, storage space and permissions. Restore both session files or use administrative recovery. |
| A saved plate refuses to open. | The format, raw paths, checksums or saved history failed validation. | Read the named error, restore matching files and retry. Preserve the rejected session when starting a separate analysis. |
| The Assistant cannot find a service. | The address is unsaved, a key belongs to a different origin, or the program is unavailable to the launcher. | Save the provider address first. Verify key origin or sign-in, set the program path in the file if needed and check model availability. |
