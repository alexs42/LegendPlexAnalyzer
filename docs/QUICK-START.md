# LegendPlex Analyzer: Quick Start

Version 0.1.0. Internal-use software of the Stanic Lab.

LegendPlex Analyzer turns the raw flow cytometry files of one LEGENDplex bead immunoassay plate into concentrations. It runs on the operator's own computer and shows its pages in a web browser. It is a research tool that analyses one plate at a time and has not been validated for diagnostic or regulated use. This sheet leads from installation to exported results on the built-in demonstration plate.

## 1. Install

Use the copy supplied by the laboratory. The packaged application needs a web browser but no separate Python installation.

| System | File to take | How to install |
|---|---|---|
| Windows 11, 64-bit | Name ends in `Windows-x64-Setup.exe` (or `Windows-x64.zip` for a portable copy) | Double-click the installer and confirm, then choose **LegendPlex Analyzer** from the Start menu. For the portable copy, extract the ZIP file and double-click `LegendPlex Analyzer.exe`. |
| Mac, macOS 12.3 or later | Name ends in `macOS-Apple-Silicon.zip` (Apple chip) or `macOS-Intel.zip` (Intel processor) | Double-click the ZIP file, move the application into Applications, and double-click it. |
| From source | The source folder, with Python 3.10 or later | Double-click `run.bat` on Windows, or run `./run.sh` in a terminal. Allow internet access at first start and when dependencies change. |

The packaged builds carry no verified publisher, so the operating system may warn at the first opening. For a verified laboratory copy, choose **More info** and **Run anyway** on Windows. On a Mac, close the warning and choose **Open Anyway** under **System Settings → Privacy & Security** or, on Monterey, **System Preferences → Security & Privacy → General**. If a warning mentions damage or malware, stop and ask the information technology staff.

## 2. Start and open the demonstration plate

The packaged application opens a small control window. When it says **Running**, the browser opens with the Start page. **Open in browser** opens the page again, and **Quit** stops the program. The source edition prints an address in its terminal and opens the browser; Ctrl+C stops it. Each address works once: if a page asks for a new address, choose **Open in browser**, or press Enter in the terminal and open the address it prints.

On the Start page choose **Open the demonstration plate**, a simulated plate of 13 analytes with standards in duplicate, samples at two dilutions and four defects to find. For a real plate, put one FCS file per well into one folder and open that folder in the card **Open a plate**, with the certificate of analysis of the kit lot and the plate map at hand.

## 3. The five steps

The five steps stand in the top bar, and the keys 1 to 5 open them. The first four steps give guidance. Results summarises the available results. From Gates onward, the list **To review** at the left names what needs a decision. Close the Assistant if the list is hidden.

| Step | What to do on the demonstration plate |
|---|---|
| **1 Plate** | Check the plate map and the panel. For a real plate, check or enter the top standard concentrations against the certificate of the lot and confirm them. |
| **2 Gates** | Scan the contact sheet of all 96 wells. Choose **Open F7**: both bead clusters lie away from the ovals. In the item under **To review**, choose **Fit the ovals to the clusters of F7**. |
| **3 Signals** | Choose **Open G4**: the beads split into two populations. Choose the population that counts, or choose **Keep the main population** and then **Keep as it is**. Well B10 has too few beads, so its concentrations are not reported. |
| **4 Curves** | Choose **Compare with and without D2**: this standard well reads out of line, and the dashed curve shows the fit without it. In the item under **To review**, choose **Leave D2 out of every curve**, or keep it. |
| **5 Results** | Switch between **In the well** and **Adjusted for dilution**, and in the table between **Replicate means** and **Wells**. Click a well value to follow it back to its beads in the strip **Chain of evidence**. |

**Undo** takes back the last analysis edit. The analysis is saved after each edit. The marks in the results read as follows.

| Mark | Meaning |
|---|---|
| `656` | This example is quantifiable. Check the status in the chain of evidence. An unmarked estimate can also mean that limits are unavailable. |
| `9.42†` | The analyte was detected below the lower limit of quantification. The estimate is for information only. |
| `< 8.82` | The signal is below the detection threshold. The number is an upper bound on concentration. Keep the bound in place of zero. |
| `> 20,000` | The signal reached the upper reporting threshold. Use a higher dilution to resolve this lower bound. |
| `1 of 2 wells` | The mean rests on one of two replicate wells. |
| `–` | The result cannot be given, for example because too few beads contributed or no curve was usable. |
| `withheld` | The identity of the bead is uncertain in that well; open the well on Gates. |

## 4. Export

Choose **Export** in the top bar. The **Results workbook** lists replicate means, every well, standard curves, review items and decisions. The **Report** describes the methods used and lists open review items. You can print it to PDF. **Everything** downloads the main files and selected figures in a ZIP file. Download the results plot separately.

The report says whether you used the Assistant and whether all requests stayed on this computer or your own network. For outside requests it gives the number sent to each kind of provider and says that sample and group names were replaced by codes.

**Where to go next.** See the [User Manual](USER-MANUAL.md) for worked examples and troubleshooting, [The Assistant and Privacy](ASSISTANT-AND-PRIVACY.md) for model settings and [Methods and Validation](METHODS-AND-VALIDATION.md) for the calculations and their limits.
