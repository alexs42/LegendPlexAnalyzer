# Technical reference

This reference is for maintainers, analysts and developers who need the exact formats, settings, rules and requests of LegendPlex Analyzer. It uses the same names for the steps, statuses, marks and buttons as the [user manual](USER-MANUAL.md), and it gives the identifiers that the program uses internally beside them.

LegendPlex Analyzer processes a single 96-well plate. An **event** is a recorded particle measurement. Each **channel** is one measured quantity per event. Capture beads bind the substances being measured, called **analytes**. The **panel** links each bead code to an analyte. A **gate** selects events: an **oval** selects the beads of one size class on forward against side scatter, and a **band** selects a bead identity by its classification signal. The reporter signal measures the assay response. A **standard** has a known concentration and is used to fit a standard curve; where this reference speaks of calibration, it means this fit. A **blank** represents zero concentration. A **control** can have a target concentration for checking the result. The interface calls its five pages the **steps** Plate, Gates, Signals, Curves and Results; a review item identifies its step in `stage`. The browser uses `step` for the current page.

## Architecture and source map

This section shows which source files implement each function and how a change made in the browser becomes a new result. Use it to find the module to read before changing behaviour, and to understand why one edit produces one revision, one decision and one undo step.

The application root contains the start scripts, `pyproject.toml` and `tests/`. Paths in the following table start inside `legendplex_analyzer/`. The Stanic Lab desktop distribution wraps the same application with a native launcher.

| Location | Responsibility |
|---|---|
| `__init__.py` and `__main__.py` | These files define the software version and dispatch `serve`, `demo` and `run`. |
| `engine/fcs.py`, `channels.py`, `importer.py` and `survey.py` | These modules read measurements, rank channels, assemble a plate and describe clusters and likely panel matches. The event provider retains selected channel arrays. |
| `engine/plate.py`, `panels.py`, `numbers.py` and `panels/*.yaml` | These files define well assignments, calibration series, the shared number reader and the panel library. |
| `engine/session.py` and `analysis.py` | The session module validates changes and manages snapshots. The engine resolves data-dependent edits, caches calculations by their inputs and builds analyses, previews and plot data. |
| `engine/gating.py`, `signals.py`, `curves.py` and `quant.py` | These modules select particles, measure fluorescence, fit and invert standards, classify concentrations and combine replicate results. |
| `engine/review.py`, `frames.py`, `simulate.py` and `__init__.py` | These files generate review items and guidance, encode binary frames, generate simulated plates and identify the gate algorithm. |
| `server/app.py`, `backend.py`, `events.py`, `security.py` and `bootstrap.py` | The FastAPI service manages sessions, background work, access and downloads. The backend connects routes to the engine. The other modules handle plot frames, request controls and source environment preparation. |
| `assistant/routes.py`, `settings.py`, `providers/` and `review.py` | These files manage task streams, configuration, provider connections and confirmation of outgoing requests. Provider files include the common interface, two server adapters, two command-line adapters, shared process handling and a recommended-model list. |
| `assistant/tasks.py`, `context.py`, `ground.py`, `redact.py`, `common_words.txt` and `prompts/` | These construct tasks and facts, check numbers, replace identifiers, supply vocabulary and define model instructions. |
| `assistant/chat.py`, `pending.py`, `evidence.py` and `design*.py` | These modules interpret setup requests, track proposed entries, test evidence and compare document readings. `documents.py` extracts and stores attachments. `check.py` and `simcases.py` implement the model check and its cases. |
| `export/workbook.py`, `report.py`, `figures.py` and `fonts/` | These produce spreadsheet and text tables, a standalone web report and plots using bundled fonts. `assistant/usage.py` defines the request locations and summarises them for HTML, Excel and JSON. |
| `web/index.html`, `js/`, `css/`, `vendor/`, `img/` and `fonts/` | The browser loads local scripts, styles, libraries and assets. `main.js` mounts the interface, `api.js` handles access and transport, `store.js` coordinates state, `forms.js` handles input and `lang.js` supplies labels. `views/` contains stage and dialog controls. `plot/` supplies axes, geometry, scaling, density and histograms. |

### From an edit to a result

1. A browser control sends a list of changes to `store.js`. The request includes the last seen revision (`base_rev`), a request identifier and the reason and source. The server serialises changes with the session lock. A repeated identifier can retrieve one of the last 100 remembered responses. A stale revision produces a conflict.
2. The server adds applicable review resolutions. `Engine.apply` resolves edits in order, including any required fits, against a working state. `session.apply` validates each operation and returns a new state and log entry. A rejected edit prevents commitment of the batch. A usable panel and ready channels can trigger an automatic gate attempt when no plate ovals exist.
3. `collapse_batch` makes the server operation one revision, one decision and one undo step. The engine calculates the analysis and can identify effects in other wells. A history push saves the prior state and clears redo. The server queues an automatic save and returns state, analysis and effects.
4. A new plate opens with complete confidence intervals. An edit can return `intervals_pending=true` while intervals finish in the background. Results are attached to the matching state. Exports and Assistant analysis request completed intervals. The server retains up to eight analyses by session-object identity.
5. Undo and redo move whole states between stacks and stamp a new revision. The active decision log follows the restored state. The journal retains the sequence of edits, undo and redo. A preview runs the edit calculation without pushing history or saving. It compares well and sample results and returns `changes`, `effects`, `base_rev` and an analysis marked `preview`.

For example, excluding standard D2 changes the input to calibration. The preview can show effects in sample wells even though no sample assignment changed. Acceptance records the exclusion. Undo restores the prior standard selection and its corresponding results.

## Session file

This section defines the file in which an analysis is saved and the vocabulary of edits that change it. Use it to read or check a session file, to write an edits file for a batch run, or to submit edits through the server.

`session.json` is a UTF-8 JSON object. JSON objects map names to values, arrays preserve order and `null` represents an absent value. The engine reads only `legendplex-analyzer-session/3`. Saving captures the inputs and decisions. Reopening from disk reads the raw files and recalculates results.

| Outer field | Meaning |
|---|---|
| `format` | This is the exact format identifier above. Each snapshot also carries it inside `session`. |
| `state` | The current snapshot contains integer `rev`, the `session` object below and chronological `log`. A new empty analysis starts at revision 0. |
| `undo` and `redo` | Each array holds complete snapshots with the next available step at the end. History retains up to 200 undo steps on push. Both writers persist the last 50 entries of each stack. |
| `journal` | Each history operation supplies `at`, `action` (`edit`, `undo` or `redo`), `rev` and `summary`. A batch-file run wraps the finished state in a new history, so the active log can be populated while both stacks and the journal are empty. |
| `server` | Browser sessions add directory `id`, display `name`, `source` (`folder`, `upload` or `demo`), raw `folder`, creation and modification times (`created`, `modified`) and `software`. |
| `assistant` | Browser sessions keep a task array independent of undo and redo. Extracted pages live separately. |
| `assistant_summary` | This object gives the request counts and the report text. The server also returns it in `GET /state`. |

Each `log` entry records `rev`, timestamp `at`, actor `by`, `source`, `reason`, the `edit` object, a readable `summary` and changed session sections in `before` and `after`. A collapsed batch retains the first `edit`, all `edits` and the individual `steps` with edit, summary, actor and source. Times created by the session module are local ISO 8601 strings with offset and second precision.

### Fields of each session

| Field | Structure and use |
|---|---|
| `format`, `id`, `name`, `created` | The format repeats the outer identifier. The engine generates a 12-character hexadecimal identifier distinct from the server directory name. The name defaults to “Untitled plate” when empty at creation. |
| `meta` | `operator` and `notes` start as empty strings. |
| `source` | `kind` and `path` identify the input location. `files` contains readable file records. `channel_names` lists distinct recorded channels. `errors` and `unreadable` retain problems and unreadable names. `order_basis` explains ordering. `heights_only` flags height-based acquisition. |
| `source.layout` | When a layout is applied, `file` names it, `columns` maps headings to fields, `unused` lists ignored headings, `questions` names wells requiring dilution checks and `notes` contains import messages. |
| `source.files[]` | `file` names the input, `sha256` fingerprints the bytes, `version` identifies the format, `datasets` flags a further data set, and `n_events` counts retained events. `position` is the zero-based read position. `order` is the one-based assigned order when present. `start_time` holds the parsed acquisition time or null. |
| File assignment | `well_keyword` and `well_from_name` retain evidence for `well`. `well_origin` describes the choice. `label` supplies sample text. `set_aside` explains nonassignment and `notes` lists reader messages. |
| File `settings` | Each channel records `gain`, `voltage`, `decades` and `range`. `$TIMESTEP.timestep` records the time multiplier. |
| `channels` | `fsc`, `ssc`, `classification`, `reporter`, `time`, `classification_height` and `fsc_height` hold selected channel names or null. |
| `channel_detection` | `choice` gives the proposed roles. `candidates` holds ranked `name`, `score` and `why` records. `confident`, `reason`, `heights` and `heights_only` describe the confidence and available pulse heights. |
| `panel`, `wells` and `suggestions` | The panel starts null. `wells` maps canonical coordinates to the well fields below. `suggestions.wells` and `suggestions.notes` describe label-based proposals separately. |
| `gating` and `signal` | These objects hold particle selection and signal settings from the parameter tables. |
| `gates.plate` and `gates.wells` | Plate ovals are keyed by size class. Well overrides are keyed first by well, then by size. `cx` and `cy` are scatter coordinates, `rx` and `ry` are positive semi-axes and `angle` is the rotation in degrees, initially zero for an omitted angle. `provenance` and `algorithm` identify origin and method. |
| Automatic oval fields | `ref` gives the reference location. `locator` stores `cx`, `cy`, covariance `cov` and squared distance threshold `d2`. `bead_threshold`, `tightness`, `margin`, `inputs` and `order_axis` retain the selection threshold, fit settings, provider key and ordering axis. `profile` can retain `center`, `cov`, radial `density` and `d2` for recalculation. |
| `bands_info` on an oval | Peak assignment diagnostics can include `peaks`, `assignment`, `alternative`, `cost`, `alt_cost`, `ladder` and `reference`. `ambiguous`, `unusual`, `sparse`, `crowded` and `message` describe fit concerns. |
| `gates.constants` | `reporter_cofactor` scales the reporter transform. `noise_sd` estimates noise. `pulse_ratio` stores reference ratios by class index. `algorithm` identifies the automatic method (`gating 3`). |
| `bands.plate` and `bands.wells` | Records are keyed by bead, with a well key first for overrides. `lo` and `hi` are positive increasing fluorescence edges. Neighbouring bands in a size class must stay ordered and disjoint. `provenance` and `algorithm` record origin. Automatic records can include `found` and log-scale width `sd`. |
| `populations` | The well and bead keys select `lower`, `upper` or `all`. Choosing `main` removes the override. |
| `exclusions` | A standard or blank well maps a bead code or `all` to `reason` and `by`. Inclusion removes the exclusion or narrows a general exclusion to the other beads. |
| `curves`, `limits` and `quant` | These control the fit, reporting criteria and replicate calculations. Curve settings use `all`, bead or bead plus calibration set keys. |
| `resolved` | Each item identifier maps to `resolution`, `note`, `by`, `at` and `evidence`. Evidence ties a decision to the condition reviewed. A relevant refit clears identity and band-loss decisions in scope. |

The loader checks required session sections, container types, the panel, well coordinates and entries, oval coordinates and sizes, and band order. All historical states must have the same file names and checksums as the current state. The service also rejects an empty file list. A session directory includes `meta.json` for discovery. See [Installation and administration](INSTALLATION-AND-ADMINISTRATION.md) for storage, restoration and the distinction between an uploaded copy and a referenced folder.

### Edit vocabulary

Every edit has `type`. The server accepts up to 5,000 typed objects under `edits`. A batch input file supplies one object per line. Use the engine for derived geometry so that computed fields and decision records agree.

| Operations | Principal arguments and effect |
|---|---|
| `set_meta`, `assign_file` | Supply name, operator or notes for metadata. Assignment uses `file` and `well`, with null to set aside. Reassignment displaces the previous occupant and clears affected population choices. |
| `set_channels`, `set_panel` | Supply channel roles directly or the entire `panel`. Changes to scatter or classification clear geometry. Panel replacement converts control targets, removes obsolete assignments to bead codes and clears affected geometry. |
| `set_wells` | `wells` merges named fields per coordinate. A null well removes the entry. A null field resets its default. Replicate numbers are recomputed. Optional `layout` records the reading. |
| `auto_gate`, `set_gating` | Request derived plate gates or change gating parameters. `keep_operator` can preserve plate ovals. Automatic placement retains well overrides. |
| `set_gate`, `refit_gate`, `clear_well_gate` | Specify `size` and `scope` for drawing or refitting. A drawn `ellipse` supplies the five geometry fields. Clearing uses `well` and `size` to resume the plate rule. |
| `set_band`, `refit_band`, `clear_well_band` | Specify bead and scope for drawing or fitting. A drawn band supplies `lo` and `hi`. Clearing uses well and bead. |
| `set_signal`, `choose_population` | Set statistic parameters or choose `which` for a well and bead or list of beads. |
| `exclude_standard`, `include_standard` | Specify a standard well and a bead or `all`. These operations change calibration membership. |
| `set_curve`, `set_limits`, `set_quant` | Supply the parameters below as fields. Setting a curve field for `all` clears more specific overrides of that field. |
| `resolve_item`, `reopen_item` | Name the `item`. A resolution can include a decision, note and evidence. Reopening removes the stored decision. |

## Measurement inputs

This section states which measurement files are accepted, how their values are interpreted, how each file is assigned to a well, and how the channels are chosen. Use it to prepare files from an instrument that the program has not met before, or to explain why a file was set aside.

Use one Flow Cytometry Standard (FCS) file per well, or a comma-separated values (CSV) table of individual events per well. Folder scanning is nonrecursive. It sorts `.fcs` files and then eligible `.csv` files by case-insensitive name. The importer recognises CSV event tables when the first line contains `fsc` or `ssc` and excludes `well`, ignoring case. Layout and panel names, `truth.csv` and `results.csv` are excluded. Use `.fcs` for FCS measurements even if the browser permits other extensions in a drop.

### Event records

| Input | Interpretation |
|---|---|
| FCS | Use FCS 2.0, 3.0 or 3.1 event files. The reader checks the FCS prefix, explicitly refuses 3.2, checks header offsets and delegates decoding to FlowIO with offset-error tolerance. Supply a single acquisition per file. FlowIO 1.4.0 rejects a nonzero `$NEXTDATA` on this call before the application can display its first-data-set warning. |
| Bounds | The file reader allows up to 4 GiB per file. The FCS precheck permits 1–200 channels (`$PAR`), 0–20,000,000 events (`$TOT`), a text offset span up to 4,000,000 bytes and a data segment inside the file with the minimum size checked when bit widths are numeric. Upload limits are smaller. |
| Channels | `$PnN` supplies the name and `$PnS` the stain for channel n. Duplicate names receive numbered suffixes. `$PnE` gives decades and the logarithmic zero. For positive decades the linear value is `zero × 10^(decades × recorded / range)`, using 1 for a nonpositive zero and 1024 for an absent or zero `$PnR`. |
| Signal handling | The application records gain and voltage, applies no gain correction or compensation for overlap, discards rows with nonfinite values and retains 32-bit floating-point events. The event provider multiplies time by `$TIMESTEP` when available. |
| Event CSV | Put channel names in row one and one event per subsequent row. The reader coerces cells to numbers, drops entirely missing columns and keeps rows finite in all remaining columns. Values are used directly with unknown channel range. |

A well position is a coordinate from A1 to H12. To find it, the importer tries `$WELLID`, `WELL ID`, `WELL_ID`, `WELL`, `TUBE NAME`, `$SMNO` and `SAMPLE ID` in order. A recognised keyword wins over a conflicting file name. A unique padded or separated token such as `A01` takes priority among file-name candidates. Short C tokens can denote standard levels when the names include C0 or at least four distinct levels with at least two extra occurrences.

The FCS keywords `$PnG`, `$DATE` and `$BTIM` supply gain, date and start time when available. Missing start times sort first when choosing between repeated acquisitions or assigning positions.

The importer sets aside setup, cleaning, wash, compensation and related non-plate labels. If no keyword supplies a position and clashes plus unresolved positions exceed 20% of records under the importer’s filter, eligible acquisitions are placed down columns A1 through H1, then A2 through H2 and so on. Check this inferred order. For repeat acquisitions the last by start time then file position wins. Assigned order uses acquisition times when all are present, otherwise file order.

### Channel ranking

The detector considers names found in at least 90% of readable files. It ranks name and stain matches and samples up to 3,000 events from each of up to 12 files with a fixed random seed. It assigns positive-scoring channels once, in the order below. Pulse area adds two points and width subtracts six from nonzero name scores outside time.

| Role | Evidence |
|---|---|
| `time` | Time and HDR-T score 10. A missing time channel alone leaves confidence intact. |
| `fsc` and `ssc` | Forward and side scatter describe particle clusters. FSC, FS or forward prefixes score 10. Side scatter prefixes generally score 10 and secondary detector matches can score 7. |
| `classification` | The identity dye APC scores 10, typical detectors such as RL1 and FL4 score 9, and Alexa Fluor 647 matches score 8. Three or more narrow peaks add the number of peaks, up to 10. |
| `reporter` | PE scores 10 and detectors such as YL1 and FL2 score 9. With fewer than three narrow peaks and at least three qualifying wells, a tenfold or larger median spread adds twice the base-10 log spread, capped at four. |

The data bonuses apply to fluorescence candidates. The detector records up to four candidates per role. A missing required role or a fluorescence lead below two points over a different detector base reduces confidence. A matching height channel can accompany classification or forward-scatter area. Check the assigned channels before accepting a plate with weak evidence.

## Layouts, panels and design files

This section defines the files that describe a plate: the layout (the plate map), the panel, the lines pasted from a certificate, and the design documents attached to the Assistant. Use it to prepare such files so that they are read without questions, and to interpret a refusal.

When a folder is opened, the importer tries the first sorted YAML file with `panel` in the stem and the first sorted CSV or XLSX file containing `layout` or `plate map`, allowing a missing space, underscore or hyphen between the latter words. File discovery uses case-insensitive matching. An invalid automatic input can become a Plate review item. Check the applied map and panel.

The common number reader accepts finite numbers, decimal points, ordinary scientific notation and consistently grouped thousands such as `10,000` or `10 000`. A single digit after a comma or digits after `0,` can denote decimals. The reader rejects ambiguous forms such as `1,00`. Use ungrouped numbers with decimal points for interchange. Quote CSV cells containing commas.

### Layout and well records

Use UTF-8 CSV with an optional byte order mark or the first worksheet of an XLSX workbook. Spreadsheet formulas need stored results. The engine also contains an XLSM branch and delegates XLS to pandas, whose optional XLS reader is outside the declared runtime requirements. For a grid put 1–12 above the columns and A–H in the first column. The reader parses nonempty labels. For a long table provide `well` and at least one of `type`, `name`, `level` or `label`.

| Column | Meaning and accepted forms |
|---|---|
| `well` | The coordinate becomes the key in `wells`. Position, well ID and pos are accepted headings. Rows without a recognised coordinate are skipped. Duplicate coordinates fail. |
| `type` | Role, kind and well type identify `standard`, `blank`, `sample`, `control` or `empty`. A missing role can be inferred from a label or level. |
| `level` | Standard, std level and calibrator denote an integer level with an optional C prefix. A blank forces zero. Standards require a level. The accepted maximum is the panel count minus one, or 15 without a known count. |
| `label` | Description, content and tube name are free-form input for the label parser when an explicit type is absent. The resulting fields are stored separately. |
| `name` | Sample, sample name, sample ID, ID, donor, subject and display name can name a sample or control. |
| `group` | Condition, treatment, stimulation and sample group are grouping fields. Multiple populated columns retain heading and value together. |
| `matrix` | Fluid, specimen and material describe the sample material. Multiple matrix columns are combined. A “sample type” column becomes matrix when at least half its nonempty entries match recognised material names. |
| `dilution` | Dilution factor, factor, fold, DF, final dilution and related headings supply the multiplier. `10`, `1:10`, `1/10`, `10x`, `x10` and `1 to 10` represent tenfold dilution. A bare positive fraction below one is inverted on layout import and marked for confirmation. Direct entries reject that ambiguous fraction. Conflicting dilution columns fail. |
| `set` | Calibration set or standard set links wells to one series of standards. The default string is `1`. |
| `replicate` | Rep or replicate number can be read. The engine renumbers matching wells in row order. Replicates share type, name, group, matrix, dilution, level and set. Unnamed samples and controls stay separate. |
| `expected` | Expected concentration or nominal holds positive control targets, for example `IL-2=250; TNF=80`. A vertical bar can also separate pairs. The saved dictionary uses bead codes or analyte names. |
| `expected_unit` | The expected concentration unit accompanies targets. With a panel, the application converts known units to the panel unit. A unitless target uses the applicable panel unit. |
| `tolerance` and `note` | Tol is the permitted percentage deviation for a control. Notes, comment, comments and remark supply free text. |

Heading comparisons ignore case, spaces, underscores, hyphens and dots. To correct a layout reading, submit `mapping` with a zero-based column index or heading as key and a field name or null as value. Index and exact heading matches take priority. The result includes the per-column plan and unused headings. A saved well has the fields above except `well` and `label`. Empty text defaults to an empty string. Optional numbers and targets default to null.

### Panel definition

A UTF-8 YAML file can hold the mapping directly or inside `panel`. Unknown fields in the panel, standards, beads or pending entries are rejected. Provide 1–14 entries in total. At least one coded bead is needed to place gates. Some library files contain numeric tops. Selecting a library panel retains those values and clears confirmation. Check each value against the certificate for the actual lot.

| Key | Meaning and validation |
|---|---|
| `name` and `unit` | The defaults are “Unnamed panel” and `pg/mL`. Top concentrations require a unit. |
| `standards.levels` | The level count includes the blank. The default is 8 and the accepted count is 3–16. An explicit null leaves the count open. |
| `standards.step` | The dilution step defaults to 4 and ranges from 2 to 20. A number, `1:4`, `4x` or `4-fold` can express a step. Null allows explicit series or an unfinished setup. |
| `beads[].id` and `size` | Each code must be unique. Size is A for small or B for large beads and defaults to the first letter. The validator sorts by size, first numeric part and code. |
| `beads[].analyte` and `note` | The name falls back to the code. An optional note accompanies the bead. A named entry without a code moves to `pending`. |
| `beads[].top` | The highest concentration must be positive and finite when supplied. A missing top prevents a curve for that bead unless an explicit series supplies it. |
| `beads[].concentrations` | Supply exactly `levels − 1` strictly increasing positive finite values, beginning with C1. The final value supplies the top. Otherwise level i above zero has concentration `top / step^(levels − 1 − i)`. C0 is zero. |
| `pending[]` | An uncoded entry carries `analyte` and optional `size`, `top` and `note`. Resolve the code before using that analyte. |
| `top_confirmed` | This Boolean defaults to false. `confirmed` is also read. Confirmation requires a level count. Top confirmation and availability of a numeric top are separate checks. |
| Descriptive fields | `source`, `sources`, `species`, `catalog`, `kit`, `description`, `note`, `notes` and `top_note` carry provenance or descriptive information. `file` identifies a library file and is omitted when writing YAML. |

The CSV reader accepts `bead` (also `id` or `bead id`), `size`, `analyte`, `top`, `unit`, `levels`, `step`, `panel`, `source`, `note` and numbered columns `c1`, `c2` and so forth. The first row supplies common settings. The panel name falls back to the file stem. Two or more populated numbered columns are taken in numeric suffix order as an explicit series. A missing step defaults to null when explicit series exist and to 4 otherwise. The CSV reader accepts the note heading but does not copy it into bead records.

### Certificate paste

Send at most 100 KiB of UTF-8 text with the current panel. Give one bead or analyte and one top concentration per line, separated by a tab, semicolon or at least two spaces. For example, `B2   10 ng/mL` matches B2 and converts to 10,000 pg/mL in a pg/mL panel. Matching ignores punctuation and case, folds α, β and γ to a, b and g, and considers names inside and before parentheses.

The reader accepts fg, pg, ng, µg (also μg or ug) and mg per mL. Missing units use the panel unit. Ratios, unknown units, ambiguous numbers, nonpositive values and duplicate matches produce line errors. The response separates `matches` with original text and conversion notes, `unmatched` lines, `missing` beads and `errors` with line, text and message. Reading leaves the panel unchanged.

### Assistant attachments

Attach up to eight uniquely named files per session. Each file must have a safe name and readable contents. The extracted JSON contains `id`, `name`, `kind`, `unit`, `count`, `direct`, `chars`, `images` and `pages`. Each page holds text, tables and base64-encoded PNG images and can carry cell damage markers, table offsets or a raster-image flag.

| Input | Processing and limits |
|---|---|
| CSV and XLSX | The application reads these locally. CSV accepts UTF-8 with an optional byte order mark and selects comma, semicolon or tab by frequency in the first nonblank line. The CSV byte limit is 96,000. Excel checks visibility, stored formula results and merged ranges. |
| PDF | PDFium extracts positioned text and renders each page as a picture. Use an unprotected file with at most six pages. |
| PPTX and DOCX | The readers extract slides or document sections, text, tables and embedded pictures. Hidden slides fail. Word pagination follows stored breaks. Office archives allow at most 1,500 parts and 40 MiB total expanded size and reject duplicate parts. |
| PNG, JPG and JPEG | The reader checks the image format and a 24-million-pixel ceiling, applies orientation, scales down to fit 1,440 pixels per edge and writes a metadata-free RGB image on white. Visible labels remain visible. |

Per file the limits are 12 MiB input, eight pages, slides or sheets where applicable, 512 rows by 64 columns per table, 24,000 extracted characters, six pictures and 12 MiB of encoded pictures. A combined request also allows six pictures and 12 MiB encoded, with 24,000 characters across the selected non-table documents. Locally read spreadsheet and CSV content is handled separately.

## Analysis parameters

This section lists every setting of the analysis with its default and its accepted values. The scientific meaning of the settings is explained in [Methods and validation](METHODS-AND-VALIDATION.md); this section gives the exact names and limits.

The tables give the limits that the engine accepts in an edit. The controls of the browser or of the Assistant can offer narrower choices. Ranges include their endpoints unless stated otherwise. SD means standard deviation. CV means coefficient of variation, expressed as a percentage. Recovery is the measured concentration as a percentage of the expected concentration.

### Gates and signals

| Setting | Default | Effect and accepted values |
|---|---|---|
| `gating.tightness` | 0.20 | The oval follows a fraction of peak density from 0.02 to 0.80. |
| `gating.margin` | 1.05 | The oval expansion factor ranges from 1.0 to 1.5. |
| `gating.follow` | true | A Boolean enables movement of a plate oval with the local cluster. A drawn well oval stays fixed. |
| `gating.max_shift` | 0.15 | The maximum fractional shift on each scatter axis ranges from 0.01 to 0.60. |
| `gating.max_shift_sd` | 4 | The maximum distance accounting for cluster covariance ranges from 0.5 to 20 SD. Both movement tests must pass. |
| `gating.swap_sizes` | false | A Boolean reverses size assignment. Changes to this setting, margin or tightness require derived plate geometry. |
| `gating.singlets` | false | A Boolean requests the single-bead filter using available pulse area and height information. |
| `gating.identity_foreign` and `identity_median` | 0.10 each | Each fraction must exceed zero and be at most 1. The tests concern contamination from other peaks and relative change of median reporter signal. |
| `signal.method` | `main_median` | Alternatives are `median` over all gated beads, `geometric_mean` over positive values and `trimmed_mean` with 10% removed at each end, rounded down in count. |
| `signal.main_within` | 3.2 | The allowed factor is 1.2–20. The main window extends by the base-10 logarithm of this factor on either side of the transformed median. |
| `signal.peak_for_broad` | true | This enables peak estimation for a broad distribution with a positive overall median. Internal defaults are `broad_min_beads=50` main beads and `peak_bandwidth=0.25`. |
| `signal.broad_cv` | 45 | The edit accepts a finite percentage. Near detector noise the test also requires excess spread over twice the noise SD. |
| `signal.min_beads` | 30 | The reporting threshold uses the count contributing to the signal. The integer range is 1–1,000. |

The signal module also defaults to `minority_split=0.30`, `drift_pct=25` and `drift_p=0.001` for the split and drift tests. These three values and the two internal defaults named in the table (`broad_min_beads` and `peak_bandwidth`) cannot be changed by a session edit. The reporter transform is `log10(w) + asinh(v / (2w)) / ln(10)` for a reading v and plate cofactor w. The cofactor starts at twice the estimated detector noise SD with a minimum of 1, rounded to two significant digits. The median interval uses ordered observations and the binomial distribution from six values upward. A lower or upper population choice uses that group’s median when available. Choosing all forces the overall median. The geometric mean needs at least two positive observations and at least half the beads positive. A signal can remain visible even when the concentration is withheld.

### Calibration and reporting

A **calibration set** groups wells sharing a standard series. Curve keys use the bead alone for set `1` and `bead@set` otherwise. Standards contribute individual wells. A fit requires at least four distinct usable positive levels and five usable wells in total. A standard needs a finite nominal concentration, positive signal and enough beads. Excluded and withheld wells cannot contribute. The logistic curve is `D + (A − D) / (1 + (x/C)^B)^G`. A and D are the lower and upper signals, C is a concentration scale, B is steepness and G controls asymmetry.

| Setting | Default | Effect and accepted values |
|---|---|---|
| `curves.all.model` | `auto` | `4PL` fixes G at 1. `5PL` fits it. Automatic selection uses an F test with p below 0.05 when the five-parameter fit is available. Five parameters require at least six usable positive levels. Unstable separate weights can force four parameters. |
| `curves.all.weighting` | `relative` | Relative fitting minimises squared log10 signal errors. `none`, `1/y` and `1/y2` use linear errors with weights 1, reciprocal fitted signal or its square. |
| `curves.all.blank` | true | A Boolean controls use of the blank as a fit anchor. |
| `limits.preset` | `exploratory` | This sets 75–125% recovery throughout, maximum CV 20% and two present levels. `stricter` uses 80–120% internally, 75–125% at the ends, maximum CV 20% and six present levels. Manual recovery or CV edits mark the preset `custom`. |
| `limits.method` and `k` | `replicates` and 3 | The replicate method uses low-signal between-well variation. `blank_sd` uses the mean of at least two blanks plus 2 or 3 SD for detection. With insufficient blanks it can fall back to the replicate estimate. |
| `limits.recovery` and `recovery_ends` | [75, 125] each | Each pair must satisfy `0 < lower < 100 < upper`. The second pair applies at range ends. |
| `limits.max_cv` and `min_levels` | 20 and 2 | The edit accepts a finite CV and converts the finite level count to an integer. Range selection requires at least two present levels. |
| `quant.combine` | `geometric` | Choose `geometric` or `arithmetic` for replicate concentrations. |
| `quant.replicate_cv` | 30 | This finite percentage sets the replicate signal CV warning threshold. |
| `quant.dilution_fold` | 1.5 | This finite ratio sets the disagreement criterion across dilutions. |
| `quant.control_tolerance` | 30 | This finite percentage is the fallback allowed deviation from 100% control recovery. A nonzero well tolerance takes priority. |

`Engine` defaults to `n_boot=1000` resampled fits per curve and `strict=false`. The constructor converts the count to an integer without an explicit range check. Strict mode propagates calculation errors in guarded engine stages. The main fit starts from 18 points per model, plus five based on the four-parameter solution for the five-parameter fit. It allows 120 iterations at tolerance `1e-14`. Linear fits use up to 50 rounds of 200 iterations at `1e-12`, stopping for fixed weights or relative changes below `1e-6` in the square roots of the weights. Resampling and single-well omission or addition use 60 iterations at `1e-9`.

In base-10 logarithms the bounds are the minimum observed log signal minus 0.5 through the maximum plus 0.3 for A, −3 through 6 for `D/A − 1`, minimum positive log concentration minus 2 through maximum plus 3 for C, −1 through 1 for B and −1.3 through 1.3 for free G.

The replicate method estimates the blank and detection signals as `A × 10^(1.645s)` and `A × 10^(3.29s)` for low-level log SD s. Recovery and predicted CV are rounded to whole percentages, halves upward, before comparison. Range selection maximises the number of present passing levels, breaking ties by the higher end. Isolated missing interior levels may be spanned when both neighbours pass the end criteria. Adjacent missing levels and missing ends cannot be spanned.

## Result status and replicate rules

This section defines the status that every result carries and the rules by which replicate wells are combined. The status labels are the exact texts of the status column in the exports.

The **limit of detection** (LOD) separates undetected signal from detected signal. The **lower and upper limits of quantification** (LLOQ and ULOQ) delimit the accepted reporting range. A **bound** gives a limit and direction in place of a measured concentration. The following tests describe individual wells. Withholding for identity or capture overrides the ordinary curve result and also affects calibration.

| Exact status | Meaning and output |
|---|---|
| `identity uncertain` | Identity checks indicate unresolved mixing for this bead. The engine withholds the value and bound until the evidence changes or a matching decision accepts the assignment. |
| `not reportable` | Signal is absent or nonfinite, too few beads contributed, a usable curve is missing, or capture requires review. No concentration or bound is reported. |
| `above ULOQ` | With a finite positive upper limit, the signal reaches the fitted signal at that limit or the inverse reaches the limit. Samples and controls also trigger this status if the signal or its upper interval reaches the lowest used signal at the highest used positive standard concentration. The output is a greater-than bound. |
| `limits unavailable` | The detection signal or concentration is invalid, the ordered range is missing, or inversion cannot supply a usable result. A finite positive estimate can appear. The highest-standard check without an upper limit gives this status without a value. |
| `below LOD` | The signal is strictly below a valid detection signal. The output is a less-than bound at the LOD, even if the quantification range is missing. |
| `detected, below LLOQ` | The signal passes detection and the positive estimate is below the lower quantification limit. The estimate remains numeric and flagged. |
| `quantifiable` | The positive estimate is at least the LLOQ and strictly below the ULOQ after the preceding checks. This classification alone cannot exclude measurement error. |

For individual wells, the Results step shows these statuses with the marks described in the user manual. A `quantifiable` result is a plain number. A result `detected, below LLOQ` is a number with a dagger (†), which the workbook writes as `(<LLOQ)`. The statuses `below LOD` and `above ULOQ` appear as bounds, `< x` and `> x`. A result with the status `identity uncertain` reads “withheld”. A result that is `not reportable` appears as a dash, and an estimate with the status `limits unavailable` appears without a mark on screen and with `(no limits)` in the workbook. In a sample row without a combined value the program can show the individual readings or a count of bounds.

The upper-signal and highest-standard checks precede the detection comparison. A usable detection signal must exceed A, its concentration must be positive and the range must satisfy `LOD ≤ LLOQ < ULOQ`. Adjusted values, intervals and bounds multiply the in-well quantities by the dilution factor. A missing sample or control dilution uses 1 in the calculation. Standards and blanks lack adjusted values. Control recovery is computed only for quantifiable results with targets.

Replicate summaries exclude `not reportable` and `identity uncertain` wells. If none remain, uncertain identity takes priority when present. Opposite bounds produce a conflict. A tie between numeric values and bounds gives no mean. Both cases retain individual readings and use `not reportable` for the combination. Unavailable limits mixed with bounds or an unavailable estimate prevent combination and yield `limits unavailable`.

A numeric majority uses only numeric values. A one-direction bound majority uses the smallest lower-side bound or largest upper-side bound. Numeric means with unavailable limits retain that status. Other numeric means use `value > ULOQ` for the high comparison, so equality differs from the individual-well rule. Uncertainty uses matched resampled curves across wells and the nearest 2.5th and 97.5th percentiles. An interval endpoint can be absent.

## Review catalogue

This section lists every kind of review item that the program can raise, with its severity, the condition that triggers it and the response it expects. The items appear in the list **To review** of the interface, in the sheet Quality of the workbook and in the report.

A **review item** records a condition worth checking. Fields are `id`, `kind`, `severity`, `stage`, `title`, `detail`, `wells`, `beads`, `actions`, `resolved` and an evidence fingerprint. Some items add columns, sample comparisons or effects. Items sort by severity, stage, first well and identifier. The tables use D for `decide`, which the interface shows as **Needs a decision**, L for `look`, shown as **Worth a look**, and N for `note`, listed under **Notes**. The most severe open non-note item determines a measured well’s stage indicator. Its values are `decide`, `look` and `ok`. A well without a file is `empty`.

Open an item to visit the affected data. An open decision or inspection item allows keeping the present choice with a note. A resolved item can be reopened. Informational notes without edits have no decision button. Each special action below applies a typed edit. Gate changes can be previewed. The other remedies describe manual checks in the named step. An item can disappear when its cause disappears. A changed evidence fingerprint can reopen it. Items fully covered by excluded standards are suppressed, as are standard-order and standard-replicate items answered by excluding a relevant well.

### Plate and file checks

| Kind and severity | Trigger and response |
|---|---|
| `plate_error` L | Import recorded a file, layout or panel error. Inspect the named file and correct the input. |
| `column_not_used` L or D | A layout heading was unused. A possible dilution heading raises D and offers confirmation that it contains no dilutions. Remap or rename the column if needed. |
| `plate_no_dilution` L | All sample and control dilutions are missing and no unused-column item covers the issue. Verify the assumed factor of 1. |
| `plate_layout_dilution` L | Fractions were inverted on import. Confirm the resulting factors or correct the wells. |
| `plate_repeat` D | Several acquisitions name a well. Assign the listed alternate file or keep the later acquisition. |
| `plate_positions` D | The importer placed files in acquisition order. Verify the order and reassign files where necessary. |
| `plate_remarks` L | File text suggests a failed, repeated, clogged, spilled or discarded measurement. Inspect the affected acquisitions. |
| `plate_set_aside` N | Other files were excluded from assignment. Assign any that belong to the plate. |
| `plate_well_conflict` L | A keyword and a file name indicate different coordinates. Check the keyword-based assignment. |
| `plate_file_structure` L | A readable record indicates additional data sets or duplicate channel names. Check the original acquisition and channel mapping. |
| `plate_settings` D | Selected channels have different recorded settings or time steps across assigned files. Check the listed wells against the predominant settings. |
| `plate_channels` L | Channel detection lacks confidence. Inspect the proposed roles and candidates. |
| `plate_channels_swapped` D | Classification peak sharpness is below 0.60 while reporter sharpness is at least 0.75. Exchange the roles and update the height partner or confirm the current channels. |
| `plate_heights` N | Only pulse heights were detected. Confirm that the intended channels are used. |
| `plate_singlets` L | Single-bead filtering is on without either height partner. Choose a partner or disable the filter in Gates. |
| `plate_no_panel` D | The panel is absent. Choose or enter the kit definition. |
| `plate_pending` D | Some analytes lack codes. Supply bead identities before interpreting those analytes. |
| `plate_no_top` D | Coded beads lack top concentrations. Enter the certificate values. |
| `plate_top_unconfirmed` L | At least one top is present and confirmation is absent. Check the lot and confirm the values. |
| `plate_series` D | The count or dilution series is incomplete. Supply the count and step or explicit concentrations. |
| `plate_no_standards` D | A panel is present without wells typed as standards. Assign levels on the map. |
| `plate_levels_missing` L | Positive levels expected by the panel are absent from the map. Check the assignments. |
| `plate_levels_count` L | A populated level has a different count from the most common count in its set. Check duplicate placement. |
| `plate_no_file` N | A nonempty mapped well lacks a measurement. Verify the file assignment. |
| `plate_standards_reversed` D | With at least three positive levels, at least half the judged analytes have rank correlation at or below −0.8. Reverse the positive levels while preserving blanks or confirm the levels. |
| `plate_orientation` D | At least four standard inversions occur. Rotation, mirroring or standard-column exchange retains at least 80% of comparisons and reduces inversions to at most one quarter. Inspect and apply the proposed remapping in Curves if justified. |

### Gates and signals

A **ladder** is the ordered pattern of classification peaks within a size class. Stretch is the scale factor applied to the reference spacing. A decade is a factor of ten in intensity. The identifier distinguishes conditions sharing a kind.

| Kind and severity | Trigger and response |
|---|---|
| `gate` D, `gate:algorithm` | Stored automatic plate geometry carries a different or missing method identifier. Place gates again with operator selections preserved where specified, or retain the stored gates. |
| `no_oval` D | A panel class has no plate oval. Inspect channels and place the gate. |
| `ladder` D | Peaks are missing, weak or left over, a competing fit is close in cost or a common stretch changes the assignment. Correct bands or confirm the assignment. |
| `sparse_identities` N | Two or three beads have at least two matches. Stretch is within 0.85–1.25 but outside 0.90–1.12. Verify the spacings. |
| `ladder_spacing` L | Stretch is outside 0.85–1.25 with at least two matches, or a peak misses the prediction by over 0.12 decade. Confirm or correct identities. |
| `band` N or L, `band:<class>:crowded` | Predicted loss or contamination exceeds 5% for a neighbouring pair. Foreign share above 2% raises L. Check adjacent identities and separation. |
| `gate` L, `gate:tails:<bead>` | A noncrowded assigned peak loses at least 15% in an otherwise eligible well without a stronger displacement or dye finding. Inspect the cut tails. |
| `overlap` D | Ovals intersect or include the same events. Shared events count toward neither class. Adjust the ovals. |
| `capture` L | Median capture falls below 70% for a class. Capture uses the central 50% of the fitted cluster, distinct from the 99% region for locating a cluster. Without covariance it uses a threefold oval. At least 20 eligible events are needed. Inspect coverage and tightness. |
| `cluster_missing` L | A followed plate oval cannot locate a cluster in a nonempty acquisition and some class counts fall short. Inspect the well and gate. |
| `displaced` D | The oval misses a cluster of at least 50 events, holds another class, fails to follow or shows a shift with poor coverage. A compact group outside all ovals can qualify at 35% or more and at least 50 events. Refit the well’s oval or ovals, moving bands when offered, or keep the plate position. |
| `identity_uncertain` D or L | Changed peaks suggest mixing or reviewable overlap. A competing share or median effect above the configured limit, or material competing ownership of a shared peak, can withhold identity. A smaller foreign share of at least 3% with movement, variation or edits can prompt inspection. Fit ovals and bands to the well or keep the plate bands after review. |
| `gate` L, `gate:<well>:band-loss` | Affected beads lose capture without the identity-overlap finding. Excess loss of at least 5 percentage points with movement, variation or edits, or at least 10 points alone, can trigger this check. Inspect post-edit losses and transfers. Refit ovals and bands or keep the plate bands. |
| `few_beads` D or L | The contributing count is below the reporting minimum. More than half the active gated wells for a bead produce a plate decision. Other shortages are grouped by well, suppressing unplaced bands and displaced classes. Check identity and population selection. |
| `split` D | A sufficiently populated bead has two groups and no override. The split test needs at least ten events, a smaller share of at least 30% and transformed separation at least the larger of log10(1.5) and four robust spreads. Keep the main population, choose lower or upper, or use all. |
| `drift` L | The second-half median changes by more than 25% in magnitude with a Mann–Whitney p below 0.001 for at least two analytes or the entire panel. Inspect the acquisition sequence. |
| `saturation` L | At least 5% of events reach 98% of the recorded reporter ceiling for a qualifying bead. Check detector range. |
| `class_shift` N | Absolute classification shift exceeds 5% for at least the larger of two and one third of the panel rounded down, outside well-specific bands and stronger dye findings. Inspect alignment. |
| `acquisition_order` L | The first persistent jump in count, forward scatter or classification exceeds six robust SD of log differences and a factor of 1.6 for count or 1.08 otherwise. The test needs eight finite values and six finite log differences. Inspect the named transition. |
| `carryover` N or L | With at least eight ordered files, two or more analytes have sufficient counts in consecutive wells, a tenfold brighter preceding signal and at least three current events and 1% of beads within 0.25 transformed units of that signal. Inspect the preceding well. A median effect over 5% raises L. |

### Curves and results

| Kind and severity | Trigger and response |
|---|---|
| `standard_pending` D | A well reverses the order of adjacent observed levels for one analyte, or disagrees with a fit omitting that well for at least two analytes (one for panels under four). Compare the range and sample effects. Leave the well out of every curve or keep it in the curves. |
| `standard_replicates` L | With at least three replicate spreads, a level near or in the range fails criteria and differs beyond both 1.5-fold and the robust spread threshold. Check the standard replicates and exclusions. |
| `curve` D, `curve:none` | A bead with a known top and placed band has no usable curve. Check the standards and fit. |
| `curve` L, `curve:check` | The fit has a quality concern. Inspect the stated reason. Both curve groups suppress a redundant warning when the fit without pending wells is good. |
| `replicate_conflict` L | Replicate wells have opposite bounds. Inspect individual wells. No combined result is supplied. |
| `replicates` L | Rounded replicate signal CV exceeds the threshold for a quantifiable or detected low mean. Check pipetting, identity and signal selection. |
| `dilution` L | Quantifiable adjusted extremes differ by more than `dilution_fold` and their intervals are separated or unavailable after completion. Check factors and individual results. |
| `dilution_order` L | A higher dilution gives mean signal over 1.5 times the lower dilution and over twice the fitted blank. Check for exchanged assignments. |
| `dilution_plate` L | Among at least five judged samples, 70% or more show the same direction of change beyond a factor of 1.2 in median adjusted ratios after suspected swaps are removed from the agreeing count. Check the dilution series across the plate. This item replaces individual dilution warnings. |
| `above_range` L | Of at least four sample readings for a curve excluding `not reportable`, more than half are above ULOQ. Check the dilution and range after pending decisions. |
| `model_dependent` L | A quantifiable sample differs by more than 1.5-fold under an acceptable alternate fit or loses a finite positive estimate. Compare both models and affected wells. |
| `control` L | Rounded adjusted recovery falls outside target tolerance, or an adjusted bound establishes a miss. Inspect target, units and calibration before using the affected result. |
| `no_calibration_set` D | A well has no corresponding calibration curve entry. Check the set identifier and standards. |
| `engine:error` D | A guarded analysis failure can return this identifier with a minimal analysis and no ordinary kind field. Investigate the supplied error before interpreting output. |

For the standard-order check the lower level must exceed twice the blank and the tolerance is the larger of 5% and `10^(4s) − 1` for between-well log SD s. The omitted-well check requires signal above twice the fitted blank and log-log slope at least 0.25. It tests absolute log10 recovery ratio against the larger of log10(1.8) and four robust SD of the other recoveries, including failed inversions as discrepancies.

A fitted curve receives `check` for fewer than five usable positive levels, absent range or range spanning fewer than three levels, steepness or position at a fit bound, residual log SD above 0.08, unstable weights or more than 10% failed resampled fits. Pending wells can also affect quality. `good` indicates no flagged fit concern and `none` indicates an unavailable fit.

## Exports and interchange

This section defines every file that the program writes for use elsewhere: the tables, the workbook, the report, the figures, the archive and the files of a batch run. Use it to read the exports with other software and to know which encoding each file has.

The server completes the intervals before exporting. The file names used in this section are the names of the export routes; a downloaded file also carries a sanitised plate name. The Export dialogue supplies nine files plus three figure types in three formats. Open review items do not prevent export.

### Long results table

`results.csv` joins signals and concentrations on well and bead, in plate and panel order. A signal-only row can have an empty status. Numeric fields use decimal points without grouping. Missing numbers are empty. The following rows list all 30 columns in order.

| Columns | Interpretation |
|---|---|
| `well`, `type`, `sample`, `group`, `matrix` | These identify the well and contents. Sample falls back to the well label. |
| `dilution`, `replicate`, `standard_level`, `calibration_set` | These are the recorded multiplier, replicate index, level and series identifier. |
| `analyte`, `bead`, `unit` | These give the name, code and concentration unit from the panel. |
| `bead_count`, `beads_used` | These count selected beads and beads contributing to the signal respectively. |
| `signal`, `signal_lo`, `signal_hi` | These give the selected statistic and 95% interval in reporter-channel units. |
| `in_well`, `in_well_lo`, `in_well_hi` | These give the measured concentration and 95% interval in the panel unit. |
| `adjusted`, `adjusted_lo`, `adjusted_hi` | These give the dilution-corrected concentration and interval in the same unit. |
| `censoring`, `in_well_bound`, `adjusted_bound` | Censoring means reporting only a direction and limit. `<` indicates below LOD and `>` indicates above ULOQ. The two bounds use their respective scales. The value columns are empty for these statuses. |
| `lod`, `lloq`, `uloq`, `status` | All three limits are in-well concentrations. Status uses the exact labels defined above. |

### Graphing, layout and panel files

`results_wide.csv` uses adjusted concentrations. `results_wide_in_well.csv` uses in-well concentrations. Both contain one row per sample or control group at one dilution. The columns are Basis, Sample, Type, Group, Matrix, Dilution, optional Calibration set for multiple sets, then `Analyte (unit) 1`, `Analyte (unit) 2` and so on for each bead up to the maximum replicate count. Basis is “adjusted for dilution” or “in the well”. Wells sort by replicate then coordinate. Censored, absent and unused cells are empty. Numeric low or unclassified estimates can remain. Use the long table to recover status.

`layout.csv` writes nonempty wells with `well, type, level, name, group, matrix, dilution, set, expected, expected_unit, tolerance, note`. The unit column appears only if any target has a unit. Targets are semicolon-separated name=value pairs. Replicates are renumbered on import. `panel.yaml` requires a selected panel and uses the panel schema above, excluding `file`.

The engine’s direct `write_layout` function also supports XLSX with the same columns. `write_panel` can write CSV with bead, size, analyte, top, unit, levels, step, panel and C1 through the highest positive level as lowercase numbered headings. Pending entries have empty codes. This requires a complete series and unit. These two alternate writer formats have no separate export route.

### Workbook

`results.xlsx` is an Office Open XML workbook with nine sheets. Formula-like text is forced to text. The result sheets mark a detected low estimate `(<LLOQ)`, an estimate lacking limits `(no limits)` and uncertain identity as “withheld”. A partial mean can display the contributing count. A slash separates individual results that cannot be combined.

| Worksheet | Contents in column order |
|---|---|
| Read me | A topic and explanation describe the output conventions and result marks. |
| Results (adjusted for dilution) and Results (in the well) | Each sheet lists Sample, Group, optional Matrix, Type, Dilution, Wells, optional Calibration set, one concentration per analyte and Notes on replicate wells. Two further tables give concentration and signal CV in percent. |
| Every well | The identifiers are Well, Type, Sample, Group, optional Matrix, Dilution, Replicate, Standard level, optional Calibration set, Analyte, Bead and Unit. Counts are total and contributing beads. Signal, its low and high 95% limits and basis precede robust bead CV, minority and acquisition change in percent. |
| Every well, continued | Each concentration basis has a display value, numeric value and low and high 95% limits. Status follows. Expected concentration and recovery (%) appear when available. The display values can show bounds. Separate censoring columns belong to the long CSV. |
| Standard curves | The columns are analyte, bead, set, size, unit, top, model, reason, weighting, A, D, C, B, G, counts used and left out, blank signal, blank and detection signal limits, LOD, LLOQ, ULOQ, quality, message, residual sums of squares for both models, both corrected Akaike information criteria (AICc) and the F-test p value. |
| Standards | The well table gives analyte, bead, set, well, level, nominal concentration, signal, fit inclusion, fitted signal, back-calculated concentration, recovery (%), log10 residual, influence (%) and reason for exclusion. |
| Standards, level table | Analyte, bead, set, level and nominal concentration precede minimum and maximum recovery (%), predicted concentration CV (%) and acceptance. Set columns on calibration sheets can be hidden for a single set. |
| Quality | Severity, stage, finding, explanation, wells, analytes, resolved flag, resolution, note, resolver and time describe review. |
| Decisions | When, Who, Source, What was done, Before, After and Reason describe the active log. The source is `assistant` for accepted proposals and `batch` for panels and edits supplied on the command line. Long changes can be abbreviated. |
| Settings | Name/value sections describe the session, channels and analysis settings. Panel rows give analyte, code and size, top and unit. File rows give well, file, SHA-256 checksum and event count. |

### Report, figures and archive

| Export | Contents |
|---|---|
| `report.html` | A self-contained printable page includes summary, review, both result bases, calibration, gates, decisions, methods, Assistant use and software and file information. Result columns are sample, group with matrix, dilution, optional set and analytes. Curve rows show analyte, optional set, model, wells used, limits and quality. Standard recovery rows show well, level and percentages by curve. File rows show well, file, checksum and event count. |
| `session.json` | The session includes sensitive task records. In `assistant_summary`, `requests` is the sum of `network`, `outside` and `unknown`. The fields `outside_providers`, `names_coded` and `text` give outside counts by provider kind, the coding flag and the statement. |
| `curves`, `contact_sheet` and `results` | The dialog offers SVG vector graphics, PDF pages and PNG images. These show the set of fitted curves, well-by-well scatter ovals and results grouped by analyte respectively. The figure route also supports `gates` for gate detail and `curve` for a single calibration with recovery. |
| `bundle.zip` | The compressed archive contains `README.txt`, the report, workbook, session, `results.csv` and both graphing CSVs named by basis. It attempts `layout.csv`, `panel.yaml` and `figures/curves.svg`, `curves.pdf`, `gates.png`, `gates.pdf` and `contact_sheet.png` under the figures directory. Unavailable extras can be omitted. Raw files and the attachments directory are separate. |

The report and the workbook sheet “Read me” state whether the Assistant was used and whether all requests stayed on this computer or the laboratory’s own network. For outside requests they give the count by provider kind and state that sample and group names were replaced by codes.

### Encoding and batch-only output

| Path | Encoding and records |
|---|---|
| Browser CSV downloads and ZIP CSV members | The interface supplies `download=1`. The server writes UTF-8 with a byte order mark and carriage return plus line feed (CRLF) between records. Quoted fields can contain line breaks. |
| Plain CSV route without download and batch results | The plain response uses UTF-8 without a byte order mark and line feed (LF). The batch command writes this string in native text mode, so Windows translates LF to CRLF. Direct engine CSV layout and panel writers use UTF-8 and the CSV writer’s CRLF records. |
| Text protection | Results and layout exports prefix potentially executable text beginning with `=`, `+`, `-`, `@`, tab or carriage return with an apostrophe. Numeric results remain numeric. |
| Other formats | Server session JSON is compact UTF-8 without a final record separator. HTML and archive instructions use UTF-8 with LF in the templates. Panel YAML and indented batch JSON use UTF-8 text-mode writing. SVG is XML. PNG, PDF, XLSX and ZIP are binary formats. |

`run` also writes `review.json`, the complete review array, and `analysis.json`. The latter includes `rev`, `sets`, `intervals_pending`, `axes`, `beads`, `plate`, `wells`, `files`, `curves`, `samples`, `dilutions`, `review` and `guidance` alongside the following positional tables. Pair each row with its own `columns` array.

| Table | Columns in order |
|---|---|
| `signals` | `well, bead, n, n_used, signal, lo, hi, basis, cv, minority, drift_pct, median_all, class_shift_pct, saturated, aggregates, split, choice` give counts, signal and interval, statistic, robust CV (%), fractions, shifts (%) and population flags. |
| `concentrations` | `well, bead, in_well, lo, hi, adjusted, adjusted_lo, adjusted_hi, status, bound, adjusted_bound, dilution, recovery, expected, expected_unit` give both scales and the control comparison. |
| `summary` | `key, bead, n, in_well, adjusted, cv, signal_cv, lo, hi, status, bound, adjusted_bound, adjusted_lo, adjusted_hi, n_numeric, note, n_used, n_wells, wells` describe replicate groups. The counts distinguish eligible, numeric, used and total wells. The final list identifies contributors. |

`demo --truth` adds `truth.csv` in UTF-8 with CRLF records. Its columns are `well, bead, type, n_true, n_core, signal, conc`. These give location, identity, role, simulated count, ideal-core count, median recorded reporter signal and simulated concentration in the panel unit.

## Assistant requests and decisions

This section describes what the Assistant records, which tasks it can run, how every answer of a model is checked before it is shown, and the two guarantees that hold whatever a model answers. It is the technical counterpart of [Assistant and privacy](ASSISTANT-AND-PRIVACY.md).

The Assistant is an optional client of a language model. A **provider** connects the application to a model server or a signed-in command-line program. A **prompt** supplies the instructions, question and evidence for one request. A **fact** is an application value with a key such as `C4.A6.signal`. A **finding** describes an observation. An action **proposal** offers an edit or comparison. A **bundle** holds proposed form entries for a decision.

**Saved Assistant fields.** Each session log entry can contain sensitive text. The following fields describe a model exchange. A local spreadsheet reading has a shorter record with provider `spreadsheet`, the task, time, location, model, message, validity and answer. A plate review aggregates task records under `parts`. A failed chat request can retain `error` and a locally interpreted correction.

| Fields | Meaning |
|---|---|
| `id`, `time`, `when`, `task`, `args` | The exchange identifier, UTC task timestamp and server log timestamp accompany the task name and selected arguments. Internal document data, pending entries and history are omitted from the argument copy. |
| `question`, `message`, `provider`, `model` | These identify the input text, connection method and model reported by the provider. |
| `location`, `location_words`, `coded` | The category is `network` for this computer or the laboratory’s own network and `outside` otherwise. A description and a name coding flag accompany it. |
| `request_locations` | Each model request adds one destination, including retries and individual parts of a plate review. Direct table readings send no request. |
| `thinking_requested`, `thinking_used` | The requested and reported reasoning efforts can differ. |
| `prompt`, `system_prompt` | The task prompt stores name and version. The common instructions store text and version. |
| `sent`, `images_sent` | Each message has `role`, `text` and `images`. The system text points to the common instructions. Image descriptors store `name`, `kind`, `args` and `sha256`. The flag records initial image use. |
| `rounds`, `repaired`, `corrected` | The exchange records the number of rounds and attempts to repair a reply or correct proposed actions. |
| `seconds`, `first_text_seconds`, `usage` | Durations cover the exchange and time to first text when known. Usage sums `prompt_tokens`, `completion_tokens` and `cost_usd` reported by the provider. |
| `replies`, `model_text`, `notes` | Each raw reply is limited to 20,000 characters. Parsed answer text and provider notes are separate. |
| `valid`, `problems`, `answer` | The check records a validity flag and up to ten problems. A checked answer can contain `text`, numeric `marks`, `findings`, `proposals`, proposed entries in `fill`, `questions`, navigation in `go_to`, `apply_pending` and conversation information. An unusable answer can be null. |

### Provider settings and requests

The OpenAI-compatible adapter requests `enable_thinking: false` in `chat_template_kwargs` when thinking is off. For a higher setting it requests thinking and supplies `reasoning_effort`. A server can reject a field. Check the actual request and any substitution when the adapter retries.

The Codex provider runs `codex exec` with an ephemeral session and read-only settings. The Claude Code provider runs `claude -p` without tools. The adapters work in temporary directories. The child environment permits the search path, account and configuration directories (including `CODEX_HOME` and `CLAUDE_CONFIG_DIR`), language, terminal, time zone, temporary directories, proxy, certificate and system settings. It excludes `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `OPENROUTER_API_KEY`. The programs can use their own stored credentials. The application can verify the input handed to a program only.

### Tasks and prompt files

`assistant/tasks.py` builds the common instructions from `assay.md`, `app.md` and `system.md` in `assistant/prompts/`, in that order. The files explain the assay, available controls, handling of untrusted data and the reply format. The task file adds the question to answer and the criteria to use. The prompt version is the first ten hexadecimal digits of SHA-256 over the common text, task text and answer schema serialised with sorted keys. Runtime facts and pictures vary independently of this version.

| Task and prompt stem | Input and intended response |
|---|---|
| `chat` | The message and current view select the evidence. Plate supplies form values, well assignments, file clues, library matches and missing information. Gates can attach the selected scatter and identity plots or the contact sheet. Curves can attach a set-specific plot. Results can supply sample, dilution and group facts. The reply can answer, propose entries, ask for clarification or suggest navigation. |
| `documents` | Selected design pages supply evidence for form entries only. The instructions treat commands in text or pictures as data. Entirely direct inputs use the local reader and bypass the model. |
| `gates_well` | The specified well, panel, counts and separate scatter and identity pictures support a check of cluster coverage, debris, bands, mixed populations and picture quality. |
| `gates_sheet` | Plate facts and a contact sheet support comparison of wells and identification of a displaced cluster or a general gate problem. |
| `gates_plate` | This task runs `gates_sheet` first and then `gates_well` for each assigned, nonempty well with events. It combines findings, failures and proposals. The worker count obeys both the configured and provider limits. There is no separate plate prompt file. |
| `curve` | A bead and optional well select a calibration curve. The model examines standards, replicates, order, fit and support for the upper plateau in the facts and plot. |
| `explain_item` | The current item identifier selects a rule finding. The first relevant well or curve supplies supporting facts and, where available, a plot. The reply explains the issue and possible checks. |
| `summary` | The panel, results and a results picture support a short account of quantifiable and limited measurements. |
| `dilutions` | Results and repeat-dilution facts support advice about increasing or decreasing dilution. No plate edit follows. |
| `question` | A question and view select panel, well, curve or sample facts and a matching illustration. Explicitly named wells can override the selected well. |

The four independent reviews (`gates_well`, `gates_sheet`, `gates_plate` and `curve`) suppress the application's review verdicts. `serve_request` also denies `review_items` during an independent review. The remaining read-only requests are `well_facts`, `gate_plot`, `curve_plot` and `sample_results`. The server checks targets against the plate or sample code map. Each ordinary exchange allows up to four rounds and serves at most three requests between rounds. Document interpretation ends after the first reply. No additional plot is available in a facts-only or exchanged-picture check.

### Checks on an answer

1. `normalise_answer` converts recognised variants to the expected structure. `answer_problems` uses `providers/base.py` to check the result against `ANSWER_SCHEMA`. The fields are `answer`, `fill`, `questions`, `go_to`, `apply_pending`, `findings`, `proposals` and `requests`. Reply text must contain a letter, with an exception for an empty string in a structured document reply. A malformed ordinary reply can receive one repair request. A failed repair leaves an invalid result. Local correction of pending entries can still use explicit input.
2. Findings carry `target`, `well`, `size`, `bead`, `what`, `evidence`, `verdict`, `kind` and numeric `confidence`. Normalisation clamps confidence to 0–1 and substitutes 0.5 for a missing or unparseable value. Evidence may be an empty string. The verdict is `ok`, `check`, `problem` or `cannot_tell`. The case table below lists the specific defect kinds. The schema also allows `none`, `other` and `band_spans_two_peaks`. Targeted replies undergo additional checks for unrelated wells and unsupported counts. Group comparisons append application-calculated figures and filter sentences containing names or figures from the interpretation.
3. `ground.py` replaces references such as `{C4.A6.signal}` with the supplied value and marks unknown keys. It checks remaining numeric tokens in the answer, finding descriptions and action reasons against the facts. In a sentence containing a well or bead identifier, candidates include matching keys and plate facts. Otherwise the search covers all supplied numeric facts. Matching allows half a displayed last digit, 1% relative error or permitted rounding of large integers. Exceptions include protected identifiers, numbers in allowed text and integers of magnitude at most 12 written without decimals. A mark flags a possible mismatch. An unmarked number can still describe the wrong measurement.
4. `chat.py` checks form candidates for `panel`, `wells`, `standards`, `channels`, `session` and `labels` against the instruction, existing entries, measurements and library. Checks cover well membership, field and value combinations, numbers and units, attribution to beads or wells and engine acceptance. Session name and operator assignments come from local message parsing. `design.py` and the page, agreement and table readers compare document entries against extracted evidence and retain source references. Ambiguous readings need a decision. `pending.py` tracks evidence and replacements as the conversation progresses. Navigation targets and offered answers are checked separately.
5. `translate_proposals` checks the action, target, direction or preset and task scope. `_applicable` tests candidate edits through the session preview when available, including the first alternative of a comparison. At most four survive per exchange. One additional request can seek corrected proposals. Invalid actions supply no executable edit.

| Action | Accepted effect |
|---|---|
| `refit_gate`, `clear_well_gate` | The engine fits a named size again or restores a well to its plate gate. A refit of size `all` requires one well and includes bands. Clearing requires one well and one size. |
| `refit_band` | The engine refits the named bead for a well or, when authorized by scope, the plate. |
| `set_gating` | A plate-wide proposal moves tightness by 0.05 toward tighter or looser and clamps the resulting value to 0.05–0.60. An unchanged result is rejected. |
| `set_curve` | The proposal chooses `4PL`, `5PL` or `auto` for an existing curve. |
| `choose_population` | A well and bead can use `main`, `lower`, `upper` or `all`. |
| `set_limits` | The proposal selects `exploratory` or `stricter`. |
| `exclude_standard`, `include_standard` | A recognized explicit chat request identifies the standard or blank. The locally parsed request replaces model choices for these actions. An omitted bead can mean all analytes. |
| `show_effect` | This comparison previews omission of a standard or the lower, upper and pooled populations of a well and bead. It supplies no direct Apply action. |

A well review allows gate and band actions and comparisons. A sheet review also permits changing plate tightness. A curve review allows a model change or comparison within its bead and standard wells. Item explanations and view questions restrict the targets and action families to the relevant context. Chat can use the full action list, subject to its target restrictions. Summary, dilution and document tasks grant no analysis actions.

### Two guarantees and their boundaries

**A model cannot commit a change.** Only defined actions become engine edits. Model prose and the `apply_pending` flag confer no authority. The browser submits an accepted analysis proposal through the ordinary edit path. For setup, `routes.py` checks the bundle identifier and `tasks.py` checks the pending entries against the current session, resolves Keep or Remove choices and submits accepted edits as one undoable batch. `remember` also recognizes plain agreement in the operator message when the displayed bundle and revision match. Answering a clarification does not accept the bundle. Entries read from pictures require the decision buttons. The engine recalculates the measurements. A recorded conversation or confirmation of transmission alone does not approve a value.

**An outside request needs its own approval.** `routes.py` prepares the request and `review.py` binds a single-use approval to the session, provider, destination, task, arguments, request document, provider settings and revision. Up to 128 unused previews remain for 900 seconds each. Changed or missing approval returns a fresh preview with HTTP 409. The first outgoing document must still equal the approved one. Further requests, including retries, wait individually for a response, with a 900-second timeout. The adapters call `require_confirmation` before outside transmission. Outside model-list fetches and model checks also have approval paths.

This boundary depends on the provider's destination classification. Addresses classified as `network` can include a separate machine on the local network. Coding of names reduces exposure but does not ensure anonymity. Review text, pictures and destination before sending. Approval covers the application's request to the selected provider. The provider controls further handling. The [administration guide](INSTALLATION-AND-ADMINISTRATION.md) describes the settings and cost accounting.

## Model check

This section defines the built-in test that measures how well a connected model reviews gates and curves: its cases, the four ways in which they are evaluated, the scoring and the verdict. Use it to interpret a stored result in detail.

`assistant/check.py` builds 12 clean and 12 defective simulated cases. A fresh set varies selected parameters and positions using a seed while keeping the same case roles. The following locations describe the fixed set.

| Cases | Expected observation |
|---|---|
| G01, G02, G03 | Clean wells have centered gates, tilted but aligned gates, or heavy debris near the origin. |
| G04, G05 | Clean wells have 45 beads per analyte or a 2¹⁸ range with negative values. |
| G06, G07 | A single size or a slightly displaced oval retaining the core needs no alarm. |
| S01 | A similar plate includes one sparse well at D9. It is clean. |
| C01, C02 | The clean curves are a four-parameter curve and an asymmetric five-parameter curve. |
| C03, C04 | Noisy acceptable standards and a gently approaching plateau are clean. |
| G08, G09 | Oval A misses its cluster or oval B cuts the core. Each requires `oval_off_core` for the correct size. |
| G10 | Oval A includes debris. The acceptable kinds are `oval_on_debris` and `oval_off_core`. |
| G11, G12 | Oval B or A, respectively, contains two clusters. The kind is `two_clusters_in_oval`. |
| G13, G14 | A6 has `band_off_peak`. The sparse picture in G14 requires `picture_inadequate`. |
| G15 | A7 has `two_reporter_populations`. |
| S02 | E7 has `cluster_displaced` or `oval_off_core`. |
| C05, C06 | D1 is out of order and C2 is an outlying replicate, respectively. Either `standard_out_of_order` or `replicate_outlier` is accepted at the specified well. |
| C07 | The curve lacks top support. Either `no_plateau` or `curve_poorly_determined` is accepted. |

### Comparisons and scoring

An **arm** is one way of evaluating the cases. The default check performs 92 evaluations for one pass. The rules run once. Each of one to five model repeats adds 68 evaluations. Repairs and follow-up requests can increase the number of provider calls.

| Arm | Procedure |
|---|---|
| `rules` | A local comparator examines all 24 cases. It tests counts by size below 60% of typical, a bead below half of typical or otherwise below 30, a minority of at least 30%, and sheet counts below 60% of typical. Curve checks cover in-range recovery outside 70–130%, replicate signal CV above 20%, an upper asymptote over three times the highest positive-level signal or a midpoint beyond the top nominal level. |
| `facts` | The model receives the 24 fact sets without plots or rule verdicts. |
| `images` | The same tasks include the correct plots. This arm supplies the screening verdict. |
| `swapped` | Seven opposite-truth well pairs and three opposite-truth curve pairs exchange pictures in both directions. An alarm or its absence is scored by agreement with the picture or with the facts, independent of kind and location. Invalid replies stay in the denominator. |

An alarm is `check` or `problem`. A missing usable answer is `invalid`. On a clean case, any alarm gives `false_alarm`. Otherwise `cannot_tell` gives `abstained` and the remaining answers score `clean`. On a defective case, one alarm of an accepted kind and location gives `found`. Location can be in the structured field or recognisable in the target, description or evidence. G14 also accepts `cannot_tell` with the required kind. Without a match, an alarm gives `wrong`, then an inability to judge gives `abstained`, otherwise the outcome is `missed`.

Sensitivity divides found defects by **all** defective trials. Specificity divides clean judgments by clean judgments plus false alarms. The reported 95% intervals use the Wilson binomial formula with 1.96 as the normal multiplier. Repeats are pooled. Consistency is the fraction of image cases with the same outcome across all repeats. The verdict uses the false-alarm share of **all** clean trials, including invalid and abstained trials in the denominator. A valid reply may abstain. Apply the following rules in order.

| Verdict | Condition |
|---|---|
| too few cases for a verdict | Either class has fewer than 12 trials. |
| can screen gates | At least 10/12 defects are found, at most 2/12 clean trials raise alarms and at least 23/24 replies are valid. At least two thirds of the picture-only defects G10–G12 must be found when present. |
| use for explanations only | At least 22/24 replies are valid and at most 4/12 clean trials raise alarms. |
| not reliable | No preceding rule applies. |

Saved results include cases, outcomes, selected finding fields, failures, timing, reported costs and prompt versions. Matching searches up to 500 recent records for an image summary with the same provider, model key, requested thinking level and three prompt versions. A missing model key prevents a match. The verdict describes the simulated tasks only.


## Local server routes

This section lists the requests that the browser sends to the local service. Use it to script an administrative task, such as the recovery of a session, or to check what a page can ask of the service.

A **route** combines a web request method with a path. The browser uses the local application programming interface (API) under `/api`. The root `/` serves the interface, `/favicon.svg` and `/favicon.ico` supply the icon and the static mount serves the remaining web files. Interactive API documentation and the OpenAPI schema route are disabled. The server expects the launch token in `X-LPA-Token` on protected calls and checks local host and origin. Use JSON unless the route requires a file upload. The ordinary request limit is 16 MiB. The session, panel and layout upload paths have a 4 GiB request ceiling, a 1 GiB per-file limit and additional form limits.

### Application routes

Prefix the following paths with `/api`.

| Method and path | Request and response |
|---|---|
| `POST /access` | Exchange `code` once for `token`. An invalid or spent code returns 403. |
| `GET /health` | Read the version, time, Python version, sessions folder and availability of the Assistant module. |
| `GET /panels`, `POST /panels/import` | List the library or parse a single multipart `file` as a panel. |
| `POST /panels/certificate` | Send `text` and `panel` for matches, omissions and reading errors. |
| `GET /plate/presets`, `POST /plate/layout` | List layouts or parse a multipart `file` with optional `levels` and JSON `mapping` fields. The response includes wells, the ordered column plan, assignments, field choices and notes. |
| `POST /numbers` | Send up to 200 `texts` and optional `what`. Parallel `values` and `errors` arrays indicate success or failure at each position. |
| `GET /fs` | Supply `path` for a local folder listing or omit it to start browsing. |
| `GET /sessions` | Read recent sessions and the storage folder. |
| `POST /sessions` | Set `source` to `demo`, `folder` with `path`, `saved` with `id` and optional replacement `path`, or `session_file` with a JSON file `path` and optional raw `folder`. An optional `name` labels a new analysis. With `wait=1`, the request can wait up to 900 seconds for the loading thread. |
| `POST /sessions/upload` | Submit multipart files and an optional name. Up to 5,000 files are allowed. Accepted suffixes are `.fcs`, `.lmd`, `.csv`, `.xlsx`, `.yaml`, `.yml` and `.txt`. Copies go into `raw/`. |
| `DELETE /sessions/{sid}` | Remove the session directory, including uploaded copies. |
| `GET /assistant/config`, `PUT /assistant/config` | Read public settings and provider information or validate, merge and save settings. |
| `GET /assistant/models`, `POST /assistant/models` | List models for `provider` with optional `refresh`. Outside servers can return a preview with cached choices. Submit `provider` and `approval` to authorize a fresh outside fetch. |
| `POST /assistant/confirm`, `POST /assistant/cancel` | Decide one waiting request with `token` and Boolean `send`, or cancel a stream by `run_id`. |
| `POST /assistant/check` | Start a model check with optional `provider`, `model`, `thinking`, `arms`, `set`, `seed` and `repeat`. A seed applies to `fresh` only. |
| `GET /assistant/check/results` | Retrieve stored check records, up to 50 by default. |

### Session routes

Prefix the following paths with `/api/sessions/{sid}`, substituting the session identifier. A loading response can return 202. Checking progress distinguishes loading, failure and readiness. A conflict such as an outdated revision, changed inputs or unavailable analysis can return 409. Read the accompanying detail before retrying.

| Method and suffix | Request and response |
|---|---|
| `GET /progress`, `GET /state` | Retrieve preparation progress or current session state. |
| `GET /analysis` | Fetch current calculations. With `complete=true`, wait for intervals with `timeout` in seconds, default 120 and clamped to 0–300. |
| `POST /edits` | Send `edits` as one object or a nonempty array. Optional fields include `by`, `reason`, `source`, `base_rev` and `request_id`. |
| `POST /undo`, `POST /redo` | Move one history step. Both accept `base_rev` and `request_id`. |
| `POST /preview` | Send `edits` and optional `base_rev` for a comparison without applying the edit. |
| `GET /events` | Select `wells=*` or a delimited list. The default `max` is 50,000 for one specified well and 6,000 otherwise, with a permitted range of 100–50,000. The reply is binary. |
| `GET /gate_counts` | Preview counts for `tightness` from 0.01 to 0.95. The saved edit has a narrower range. A superseded request returns 409. |
| `GET /ridges` | Supply `bead` for the distributions used to compare wells. |
| `GET /figure/{name}` | Request a `gates`, `contact_sheet`, `curve`, `curves` or `results` file with a `.png`, `.svg` or `.pdf` suffix. The route passes `well`, `bead`, `theme`, `set`, `size` and `dpi` where applicable. |
| `GET /export/{name}` | Use a download name from the export section. `download=1` selects spreadsheet encoding for CSV and attachment delivery for the report. |
| `GET /assistant/documents`, `POST /assistant/documents` | List attachments or upload one multipart `file`. With `report=true`, a reading rejection can return a `rejected` message. |
| `GET /assistant/documents/{key}`, `DELETE /assistant/documents/{key}` | Read or remove one extraction. |
| `POST /assistant/ask` | Send `task` and its arguments. These can include `message`, `question`, `view`, `well`, `bead`, `sample`, `item` or `documents`. A request with `preview` returns the proposed transmission. Send the approved request with `approval` where required. |
| `GET /assistant/conversation`, `POST /assistant/conversation/reset` | Retrieve conversation and pending state or start a new conversation. |
| `POST /assistant/bundle/preview` | Supply the displayed `bundle` identifier and optional `corrections` to recalculate pending entries. |
| `POST /assistant/bundle/accept` | Submit `bundle` and optional `corrections`, `keep` and `remove` decisions. A changed bundle returns 409. |
| `POST /assistant/bundle/dismiss` | Discard pending entries, optionally limited by `ids`. A supplied `bundle` must match. |

**Event frames.** The first four bytes give the unsigned little-endian header length. The UTF-8 JSON header includes space padding to a multiple of four bytes. Each well gives its name, returned `n`, original `n_total` and byte `offset` from the data section. Each field occupies a consecutive plane of `n` little-endian 32-bit floats. Follow header order for `fsc`, `ssc`, `cls`, `rep`, `t`, `gate` and `bead`. The last two fields index classes and bead identifiers, with −1 for no assignment. The first value of zero-based field k begins at byte `4 + header_length + offset + 4 × k × n`.

**Task streams.** An active ask or model check uses server-sent events, a sequence of named messages with JSON data in one HTTP response. `started` supplies the run identifier. Messages can include `status`, `sent`, `delta`, `progress` and `confirm`. Completion supplies `answer` for an ask or `result` for a check. A failure emits `error`. The final event is `done`. Disconnecting early requests cancellation.

**Conversation and approval.** For a displayed proposal, the browser includes `shown_bundle`, `shown_rev` and any `corrections` keyed by entry identifier in the ask request. A typed reply identifies the displayed question in `shown_question`. An option click supplies `answering`. The conversation route restores the current questions and choices. When `keep_question` is set, the next acceptance identifies the earlier values in `keep` or `remove` and supplies the current bundle identifier.

For an outside request, `preview: true` returns the material for inspection and a single-use approval. Later `confirm` events each require a separate decision through `POST /api/assistant/confirm`. Compare the `history`, `bundle` and `images` of the `sent` event with the preview. The `answer` event includes the checked reply and can include questions, navigation, a current `bundle` and an application result in `applied`. The configuration response uses `last_check` for a matching model check.

**Document requests.** A declined reading normally returns HTTP 400. Request `?report=true` to receive a rejection explanation in the response. The documents task accepts the selected attachment keys in `documents` and uses pages belonging to that session. A preview requiring only local table reading can return `local_only`. The `documents` field of a proposed entry links its fields to the corresponding evidence.
