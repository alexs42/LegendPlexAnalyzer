# LegendPlex Analyzer

LegendPlex Analyzer 0.1.0 is an internal-use research application developed by the Stanic Lab. It converts the flow cytometry measurements of one LEGENDplex bead immunoassay plate into concentrations. The analysis runs on the operator’s computer and opens in a web browser. The optional Assistant starts disabled.

![The IL-2 calibration curve on the simulated demonstration plate. The dashed curve shows the fit without standard well D2.](docs/img/08-curves.png)

*Standard well D2 reads out of line on the demonstration plate. The dashed curve shows how leaving it out would change the IL-2 calibration.*

## What it does

- It reads event files and matches them to wells, a plate map and a kit panel.
- It separates bead sizes on scatter plots and identifies each bead population by its classification signal.
- It measures the reporter signal and flags sparse, split or uncertain populations for review.
- It fits a standard curve for each analyte and calibration set and estimates detection and quantification limits.
- It reports in-well concentrations, adjusts samples and controls for dilution and compares replicates.
- It saves the analysis and its decisions and exports tables, a workbook, a report and figures.

## Install and start

Desktop packages for Windows and macOS are attached to the [latest release](https://github.com/alexs42/LegendPlexAnalyzer/releases/latest) together with a file of SHA-256 checksums. The packages are not code-signed, so compare the checksum of a download with that file before opening it, as the release notes describe; members of the Stanic Lab may instead use the copy supplied by the lab. The application also runs from source, as described at the end of this section. Each route needs a browser with JavaScript enabled. The desktop packages include Python. See [Installation and administration](docs/INSTALLATION-AND-ADMINISTRATION.md) for checksums, first-opening warnings and storage locations.

### Windows 11 on a 64-bit Intel or AMD computer

Open the file ending in `Windows-x64-Setup.exe`, confirm installation for your account and choose **LegendPlex Analyzer** from Start. For a portable installation, extract the entire `Windows-x64.zip` distribution and double-click `LegendPlex Analyzer.exe` in the extracted folder.

### macOS 12.3 or later

Check **About This Mac** and choose the download ending in `macOS-Apple-Silicon.zip` for an Apple chip or `macOS-Intel.zip` for an Intel processor. Extract the archive, move **LegendPlex Analyzer.app** to Applications and open it.

On either desktop platform, keep the control window open while working. When it shows **Running**, the browser should open. Choose **Open in browser** for a fresh page and **Quit** to stop the application after saving finishes.

### From source on Windows, macOS or Linux

Keep the source folder intact and install Python 3.10 or later with `venv` and `pip`. Double-click `run.bat` on Windows or run `bash run.sh` in the application folder on macOS, Linux or Windows Subsystem for Linux. The script prepares a virtual environment. Allow package downloads at first start and when requirements change. Keep the terminal open. Press Enter for a fresh one-use address or Ctrl+C to stop the service after saving finishes.

## Start with a plate

Choose **Open the demonstration plate** to try all five steps on simulated data. For a laboratory plate, keep one FCS file per well in a single folder. Check the file positions, the plate map and the top standard concentrations against the kit lot certificate, including any concentrations already present in a library panel. Preserve the raw files with the saved analysis.

## Documentation

The [documentation index](docs/README.md) describes the intended readers of the seven guides.

| Guide | How to use it |
|---|---|
| [Quick Start](docs/QUICK-START.md) | Work through the demonstration plate and export the first results. |
| [User Manual](docs/USER-MANUAL.md) | Prepare a plate, inspect the analysis and resolve review items. |
| [The Assistant and Privacy](docs/ASSISTANT-AND-PRIVACY.md) | Check what a provider receives and how to review proposed entries. |
| [Methods and Validation](docs/METHODS-AND-VALIDATION.md) | Examine the calculations, verification evidence and limitations. |
| [Installation and administration](docs/INSTALLATION-AND-ADMINISTRATION.md) | Install the application, protect sessions and run a batch analysis. |
| [Technical reference](docs/TECHNICAL-REFERENCE.md) | Look up file formats, settings, review rules and server requests. |
| [Building and releasing](docs/BUILDING-AND-RELEASING.md) | Test the source, build the desktop distributions and verify a release. |

## Reporting an analysis

Cite **LegendPlex Analyzer, version 0.1.0 (Stanic Lab)**. Start with the Methods paragraph in the exported report and check it against the workbook’s **Settings** sheet and the decision log. State the kit and lot, settings changed from their defaults, manual gates or population choices, excluded standards and reasons, and the treatment of bounds and low detections. Record the number of resampled fits separately if a batch run changed `--bootstrap`. Section 5 of [Methods and Validation](docs/METHODS-AND-VALIDATION.md#5-a-methods-paragraph-for-a-manuscript) gives a manuscript example.

The application analyses one plate at a time and applies no compensation. It has not been validated for diagnostic or regulated use. Read [Known limits](docs/METHODS-AND-VALIDATION.md#4-known-limits) before interpreting a result. A quantifiable concentration can still differ substantially from the true value.

## Licence

The [PolyForm Noncommercial License 1.0.0](LICENSE.md) contains the terms and required notice. Bundled libraries and fonts carry their own licences. LEGENDplex is a trademark of BioLegend, Inc. The Stanic Lab developed LegendPlex Analyzer independently of BioLegend.
