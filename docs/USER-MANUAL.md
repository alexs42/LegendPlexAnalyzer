# LegendPlex Analyzer: User Manual

Version 0.1.0. Internal-use software of the Stanic Lab.

LegendPlex Analyzer takes the raw flow cytometry files of one LEGENDplex bead immunoassay plate and turns them into concentrations. It runs on the operator's own computer and shows its pages in a web browser. This manual is written for a bench scientist who has never seen the program and for a new member of the laboratory who must analyse a plate alone. It explains what the assay measures, how to install and start the program, what each page shows, what the program decides, what it leaves to the operator, and how to read every mark in the results.

Three companion documents cover narrower subjects. The [Quick Start](QUICK-START.md) summarises the first analysis. [The Assistant and Privacy](ASSISTANT-AND-PRIVACY.md) is for the person who connects a language model to the optional Assistant. [Methods and Validation](METHODS-AND-VALIDATION.md) describes the computations and their default settings, how the implementation was verified and what its known limits are.

## Contents

1. [What the program does and does not do](#1-what-the-program-does-and-does-not-do)
2. [The assay and what the program computes](#2-the-assay-and-what-the-program-computes)
3. [Installing and starting](#3-installing-and-starting)
4. [Preparing the files](#4-preparing-the-files)
5. [The parts of every page](#5-the-parts-of-every-page)
6. [The Start page](#6-the-start-page)
7. [Step 1: Plate](#7-step-1-plate)
8. [Step 2: Gates](#8-step-2-gates)
9. [Step 3: Signals](#9-step-3-signals)
10. [Step 4: Curves](#10-step-4-curves)
11. [Step 5: Results](#11-step-5-results)
12. [Export](#12-export)
13. [Review items and decisions](#13-review-items-and-decisions)
14. [Saving, sessions, reopening and undo](#14-saving-sessions-reopening-and-undo)
15. [The Assistant](#15-the-assistant)
16. [Good practice and a checklist before reporting results](#16-good-practice-and-a-checklist-before-reporting-results)
17. [Troubleshooting](#17-troubleshooting)
18. [Glossary](#18-glossary)
19. [Keyboard shortcuts](#19-keyboard-shortcuts)

## 1. What the program does and does not do

The program analyses one plate at a time. For that plate it places the gates that select the capture beads, identifies each bead population, measures its reporter signal, fits one standard curve per analyte and calibration set, derives the limit of detection and the limits of quantification, and reports sample and control concentrations both in the well and adjusted for dilution. The plots show how the numbers were obtained. The operator can correct the gates and assignments, and analysis edits are recorded in a decision log.

The program is a research tool with the following limits.

- It does not combine or normalise several plates.
- It applies no compensation for spectral overlap and does not apply the gains recorded in the files. Values are used as recorded, and values of channels recorded with logarithmic amplification are converted to linear values.
- It reads Flow Cytometry Standard (FCS) files of versions 2.0, 3.0 and 3.1. It does not read FCS 3.2 files.
- It cannot know the kit. Which analyte sits on which bead, the concentration of the top standard of each analyte in the kit lot, the plate layout and the dilutions must come from the operator, from a file or from a document.
- It has not been validated for diagnostic use or for studies conducted under regulatory requirements.

LEGENDplex is a trademark of BioLegend, Inc. LegendPlex Analyzer is independent software. It is not made, endorsed or supported by BioLegend.

## 2. The assay and what the program computes

### 2.1 The principle of the assay

A LEGENDplex assay is a sandwich immunoassay carried out on beads and read on a flow cytometer. It measures several soluble proteins, such as cytokines and chemokines, in one small sample. Each protein to be measured is called an analyte.

![Schematic of the assay in five panels: the sandwich on the bead, the two bead sizes on scatter, the classification peaks, the reporter distributions and the standard curve](img/00-assay-principle.png)

*Figure 1. The principle of the assay and of its analysis. Panel 1: a capture bead carries an antibody against one analyte; the captured analyte is bound by a biotinylated detection antibody, and streptavidin coupled to phycoerythrin binds the biotin. Panel 2: on forward against side scatter, the small beads (size class A) and the large beads (size class B) form two clusters. Panel 3: within one size class, each bead identity is one peak of the classification dye. Panel 4: the reporter signal of a bead population rises with the amount of analyte. Panel 5: the standards of known concentration give the curve on which the signal of a sample is read as a concentration.*

The assay proceeds in four steps.

1. **Capture.** Capture beads carry, on their surface, an antibody against one analyte. Every analyte has its own kind of bead. The kinds are mixed and incubated with the standard or the sample, so that each analyte is bound by its own beads.
2. **Detection.** Biotin-labelled detection antibodies bind a second site of the captured analyte. Capture bead, analyte and detection antibody form the sandwich.
3. **Reporter.** Streptavidin coupled to the fluorescent protein phycoerythrin (PE) binds the biotin. The more analyte a bead has captured, the more PE it carries.
4. **Reading.** The cytometer reads the beads one by one.

The beads are told apart by two properties. They come in two sizes: small beads, called size class A, and large beads, called size class B. Within a size class, the beads differ in the amount of an internal dye, the classification dye, which is usually read in the allophycocyanin (APC) channel. A bead code names both properties: the letter is the size class and the number is the dye level, so that A4 is the dimmest small bead of the 13-analyte panels and B9 the brightest large bead. The code says nothing about the analyte. Only the manual or the certificate of the kit states which analyte is on which bead.

A kit also contains a mixture of all analytes at known concentrations, the top standard. It is diluted in series, usually fourfold at each step, to give the standard levels. On the demonstration plate the levels are named C0 to C7: C0 is the blank, which contains no analyte, and C7 is the top standard. The signal of a sample is not a concentration. It becomes one only through the standard curve of the same plate, read in the same run.

### 2.2 What the cytometer records

The cytometer writes one file per well. The file holds one record per event, which can include several particles passing the laser together. For every event the file holds several measurements, called channels. Five principal roles are shown below. Time is optional, and pulse heights can also help to identify aggregates.

| Role | What it tells | Typical channel names |
|---|---|---|
| Forward scatter (FSC) | Size of the particle | FSC-A, FSC-H |
| Side scatter (SSC) | Granularity of the particle | SSC-A, SSC-H |
| Classification | Which bead identity the particle is | APC, FL4, RL1, R660 |
| Reporter | How much analyte the bead has bound | PE, FL2, YL1, B585, Y585 |
| Time | When the event was recorded | Time |

### 2.3 What the program computes

The program follows the same chain for every well and analyte. The five steps of its interface follow this chain.

1. **Size gates.** On forward against side scatter, an oval is drawn around the cluster of each bead size. Events outside the ovals, such as debris and aggregates of two beads, are not used.
2. **Identity bands.** Within each oval, the classification signal shows one narrow peak per bead identity. A band, an interval of the classification signal, selects the beads of one identity.
3. **Signal.** The reporter values of the beads in one band of one well are summarised by one number, usually the median of the main population of those beads. With the default settings a broad distribution can give the position of its highest peak instead.
4. **Standard curve.** For each analyte, a four-parameter or five-parameter logistic curve is fitted to the signals of the standard wells against their known concentrations.
5. **Concentration.** The signal of a sample well is read from the curve as the concentration in the well, and multiplied by the dilution factor of the sample to give the concentration in the original sample.

From the standards the program also derives three limits for each analyte. The limit of detection (LOD) is the lowest concentration that can be told from the blank. The lower limit of quantification (LLOQ) and the upper limit of quantification (ULOQ) are the ends of the quantifiable range, the range of concentrations within which the standards are recovered and repeated well enough to report a number. Section 11.2 explains how results outside these limits are shown. The exact rules and their default settings are given in [Methods and Validation](METHODS-AND-VALIDATION.md).

## 3. Installing and starting

The program exists in two forms. The packaged application for Windows 11 and macOS needs a web browser but no separate Python installation. The source edition runs on Windows, macOS and Linux and needs Python. Both use the same analysis code. The packaged application also asks for an address when setting up OpenRouter.

After installation, no internet connection is needed to analyse a plate. The server that the program starts listens only on the computer it runs on (address 127.0.0.1), so no other computer can reach it.

### 3.1 The packaged application on Windows 11

The packaged application runs on a 64-bit Intel or AMD computer with Windows 11.

1. Obtain the copy supplied by the laboratory. For an installed copy, take the file whose name ends in `Windows-x64-Setup.exe`. For a portable copy that needs no installation, take the file whose name ends in `Windows-x64.zip`.
2. For the installer, double-click the file and confirm the installation for the user account. Then choose **LegendPlex Analyzer** from the Start menu.
3. For the portable copy, right-click the ZIP file, choose **Extract All**, open the extracted folder and double-click `LegendPlex Analyzer.exe`. Keep the whole folder together.

### 3.2 The packaged application on a Mac

The packaged application requires macOS 12.3 or later.

1. Choose **Apple menu → About This Mac**. If the entry Chip names an Apple chip such as M1 or M2, take the file whose name ends in `macOS-Apple-Silicon.zip`. If the entry Processor names Intel, take the file whose name ends in `macOS-Intel.zip`.
2. Double-click the ZIP file, move `LegendPlex Analyzer.app` into the Applications folder and double-click the application.

### 3.3 Warnings at the first opening

The packaged builds carry no verified publisher, so the operating system may warn before it opens them for the first time. Open a copy only if it came from the laboratory. If the source of a copy is uncertain, if a warning mentions damage or malware, or if the institution blocks the application, stop and contact the information technology staff. Keep the security settings of the computer switched on.

- **Windows.** Microsoft Defender SmartScreen may show "Windows protected your PC" and call the application unrecognised. For a copy verified with the laboratory, select **More info**, check the file name, and choose **Run anyway**.
- **macOS.** Gatekeeper may state that Apple cannot check the application for malicious software or verify its developer. Choose **Done** or **Cancel**. For a copy verified with the laboratory, open **Apple menu → System Settings → Privacy & Security** within an hour (on macOS Monterey: **System Preferences → Security & Privacy → General**), find LegendPlex Analyzer, click **Open Anyway**, confirm with the password or Touch ID if asked, and click **Open** or **Open Anyway** again.

These steps follow the published behaviour of the two operating systems. The installation and the first-opening warnings were not exercised when the release was verified, so the wording on a particular computer can differ.

### 3.4 Working with the packaged application

The packaged application opens a small control window. Keep it open while working. When it says **Running**, the browser opens with the Start page. **Open in browser** opens the page again, for example after the browser was closed. **Quit**, or closing the small window, stops the application. Wait for saving to finish before switching the computer off.

Before an update, quit the application. Then install the new version, or replace the whole extracted folder or the Mac application. The installer has no automatic update and registers no uninstaller. To remove an installed Windows version, open `%LOCALAPPDATA%\Programs`, delete the folder whose name begins with `LPA-`, and remove the Start menu shortcut if no version remains. For a portable copy or a Mac, delete the folder or the application. Sessions and settings stay in place (section 14.1).

### 3.5 Starting from source

The source edition needs Python 3.10 or later from [python.org](https://www.python.org). On Windows, tick "Add python.exe to PATH" during the installation of Python.

| System | How to start | Environment created at the first start |
|---|---|---|
| Windows | Double-click `run.bat` | `%LOCALAPPDATA%\legendplex-analyzer\venv` |
| macOS, Linux | Run `./run.sh` in a terminal | `~/.venvs/legendplex-analyzer` |
| Windows Subsystem for Linux | Run `./run.sh`; the page opens in the Windows browser | `~/.venvs/legendplex-analyzer` |

At the first start, the start script creates a separate Python environment outside the application folder and installs the required packages. Allow time and internet access for installation. The script repeats preparation if the environment is missing or the requirements change. The environment variable `LEGENDPLEX_ANALYZER_VENV` names another folder for the environment.

The terminal then prints an address such as `http://127.0.0.1:8765/#code=…` and opens the browser at that address. The port is 8765, or a free port if that one is taken. The options `--port N`, `--no-browser` and `--sessions FOLDER` (the folder in which sessions are saved) can be added to the start command. Stop the application with Ctrl+C in the terminal.

### 3.6 The one-use address

The address that the program prints carries a code that works once. The browser exchanges it for an access token. Keep the address private until it has been used. A page that was opened with a used code shows **This page needs a new address**.

- With the source edition, press Enter in the terminal window in which the program runs. It prints a new address with a new code; open that address in the browser. The same applies for a second browser window.
- With the packaged application, choose **Open in browser** in the control window.

The session retains saved edits. Apply any changes in a form before closing the page.

## 4. Preparing the files

Gather three things before opening a plate.

**The raw files of one plate, in one folder.** Export one FCS file per well from the cytometer. One comma-separated values (CSV) file of events per well, with one column per channel and the channel names in the first row, is also accepted. For folder discovery the first line must contain FSC or SSC and must not contain “well”. Avoid file names reserved for layouts, panels, truth or results. Keep the files of different plates in different folders, because a session is one plate.

The program reads the well of each file from the keywords inside the file (for example `$WELLID` or `TUBE NAME`) or, failing that, from the file name. Well names of the forms `A1`, `A01`, `C_07` and `C-7` are recognised in a file name, as in `Plate_A01.fcs`. Three situations deserve attention.

- Standard levels look like well names. "C3" can mean standard level 3 or the well in row C, column 3. When the file names of a plate name the standard levels C0 to C7, a short token such as C3 is read as a standard level and not as row C. Naming the files by well position avoids the question.
- If no keyword gives a position and duplicate or missing positions affect more than 20% of the files, the program can replace even positions read from file names. It places the eligible files by acquisition time, column by column from A1, and asks for confirmation. Missing times come first, and file order breaks ties. Otherwise, for repeated acquisitions of a well, the last in that order is used.
- Files whose label or name indicates setup beads, washes, rinses, compensation or unstained controls are set aside with the reason. Files that could not be read are listed on the Plate step, and the other wells are analysed without them.

**The panel of the kit.** The panel is the list of bead codes, the analyte on each bead and the concentration of the top standard of each analyte. The bead codes and analytes stand in the manual of the kit. The top concentrations differ between lots of the same kit and stand on the certificate of analysis of the lot. A wrong top concentration multiplies every result of that analyte by the same factor, so take the values from the certificate of the lot in hand. The program contains a library of common kit panels with bead codes and analytes, and some panels include top concentrations. Check even a filled table against the certificate.

**The plate map.** The plate map states which wells hold standards and at which level, which hold samples (with name, group or condition, sample matrix and dilution factor), and which hold controls or blanks. The map can be entered in the program, imported from a CSV or Excel (XLSX) file, read from the labels typed at the cytometer, or prepared by the Assistant from a design document.

Place one plate map named `layout.csv` and one panel named `panel.yaml` in the folder for automatic use. If several files match either description, the program tries only the first of that kind in sorted order. Both can be exported from an earlier session of the same design or the same kit lot (section 12).

**What counts as dilution.** Only what was done to the sample before it was pipetted into the well counts. Buffer, beads and reagents that are added to every well in the same volumes do not count, because the standards are treated in the same way. A sample pipetted undiluted has the factor 1. Fifty microlitres of serum mixed with fifty microlitres of buffer is a dilution of 1:2, factor 2.

## 5. The parts of every page

Once a plate is open, every step shares the same frame.

**Top bar.** At the left stand the mark and name of the program, which lead back to the Start page, and the name of the session, which can be clicked to rename it. In the centre stand the five steps **Plate**, **Gates**, **Signals**, **Curves** and **Results**. A yellow bead marks the step that is open, and a diamond marks a step in which a decision is waiting. At the right stand **Undo**, **Redo**, **Export**, the keyboard symbol that lists the shortcuts, three buttons for the text size, a switch between the light look (**Ink**) and the dark look (**Night**), and the **Assistant** switch.

**Guidance line.** Directly below the top bar, a coloured bar on the first four steps states what the step found and can offer a button for the next action, such as **Go to the gates** or **Open F7**. The colour identifies the step: blue for Plate, crimson for Gates, amber for Signals, violet for Curves and teal for Results. Results shows a count summary when results are available.

**Left column.** From Gates onward, the full left column holds a small map of the plate on which a well can be chosen, and two tabs. **Analytes** lists every bead code with its analyte and a strip that shows the samples against the quantifiable range. **To review** lists everything that needs a decision or deserves a look (section 13). On the small map, a filled diamond marks a well with an item that **needs a decision** and an open circle marks a well that is **worth a look**. With the Assistant open in a window narrower than 1,700 pixels, a narrow strip replaces the column. Close the Assistant to see both tabs.

**Chain of evidence.** At the bottom of Signals, Curves and Results, a strip of five panels follows the selected well and analyte from the gated beads through the identity band, the reporter signal and the read-off on the curve to the concentration. It answers the question "where does this number come from" for any single value.

One selection of a well and an analyte is shared by all steps. Choosing a well on Gates and then pressing **5** shows the same well on Results.

**Results that changed.** When an edit changes displayed results elsewhere, a bar under the guidance line summarises the changes and offers **Undo**. It names the first limit that moved. **Show** lists up to 400 changed results when there are values to compare. A change to one well can alter results elsewhere because the limits of an analyte are estimated from the agreement of the replicate wells of the whole plate.

## 6. The Start page

![The Start page with the five-stage strip, the card for opening a plate, the demonstration plate and the recent sessions](img/01-start.png)

*Figure 2. The Start page. The strip across the top shows how a concentration is obtained from the beads. Below it, three cards open a plate from a folder, open the demonstration plate, or continue a recent session.*

**What the page shows.** The strip at the top repeats the chain of section 2.3. The three cards below it are the three ways to begin.

**What to do.**

- To analyse a plate, type or paste the path of its folder into the field of the card **Open a plate**, or choose **Browse folders** and walk to the folder, or drop the files of the plate on the area **Drop the FCS files of a plate here**. When the folder holds FCS files, the button names their number, for example **Open 96 files**.
- To try the program, choose **Open the demonstration plate**. This simulated plate is used for the worked examples of this manual (section 6.1).
- To continue an earlier analysis, choose it under **Recent sessions**. The list shows up to eight sessions, their review counts and, where available, their well counts. **Delete** removes the saved session after a confirmation; the original files outside the session remain. Copies stored inside the session are deleted with it.

While a plate is opened, a progress card names the stage: reading the files, choosing the channels, placing the gates, measuring the signals, fitting the curves and computing the concentrations.

**What the program decides.** It names the session after the folder of the raw files, or after the nearest folder above it when the folder's own name says nothing about the plate (for example a date, the name of a cytometer, or "Export"). It looks for a plate map and a panel in the folder as described in section 4.

**What is left to the operator.** The choice of the folder, and the rule that one folder holds one plate.

### 6.1 The demonstration plate

The demonstration plate is a simulated plate of 13 analytes with standards in duplicate in columns 1 and 2 and cell-culture supernatants of ten fictitious donors in two groups, named "Unstimulated" and "LPS", at the dilutions 1:2 and 1:20, each in duplicate. It carries four defects of the kind that occur on real plates.

| Well | Defect | Where it is handled |
|---|---|---|
| F7 | The bead clusters lie away from the gates | Gates, section 8.3 |
| G4 | The beads split into two reporter populations | Signals, section 9.3 |
| B10 | The well holds too few beads | Signals, section 9.4 |
| D2 | A standard well was pipetted with the wrong level | Curves, section 10.3 |

On opening, the list **To review** holds four items: three that need a decision (F7, G4 and D2) and one that is worth a look (B10).

## 7. Step 1: Plate

The Plate step defines what each well contains, which channels carry each measurement, and which analytes and standard concentrations belong to the kit. It has three tabs: **Wells**, **Channels** and **Panel**. Bead-specific results require a panel, because the panel tells the program how many bead identities to look for, and without top concentrations there are signals but no concentrations. On a new plate the natural order is therefore: panel, top concentrations, plate map, dilutions.

![The Plate step with the plate map of the demonstration plate and the Wells tab](img/02-plate.png)

*Figure 3. The Plate step on the Wells tab, with well F7 chosen. Standards are shaded in a blue scale from the blank (C0) to the top standard (C7), and the two sample groups carry different tints. The guidance line summarises the plate: 16 standard wells, 80 sample wells, the panel, the dilution factors in use and the standard series.*

### 7.1 Wells: the plate map

**What the tab shows.** The map of 96 wells at the left shows the type of each well, its standard level or its sample name, its group and its dilution. **Shade by** colours the map by **Type**, **Group** or **Dilution**. A well that has a file but no description yet is shown as "File, not described yet".

**What to do.** Choose wells by clicking one, dragging across several, or clicking a row letter or a column number; Shift or Ctrl adds to the choice. Then describe them in the form at the right.

- Choose the type: **Standard**, **Sample**, **Control**, **Blank** or **Empty**.
- For a standard, choose the **Standard level**.
- For a sample or control, enter the **Sample name**, the **Group or condition**, the **Sample matrix** (**Serum**, **Plasma**, **Cell-culture supernatant**, **Lysate**, or another matrix typed in) and the **Dilution**. The dilution is typed after "1:", and after application the line "read as 1:20" below the field shows how the entry was understood.
- The **Calibration set** identifies which standard series applies, for example one in assay buffer and one in sample matrix. Each sample is read from the curve of its own set.
- Choose **Apply to this well** (or **Apply to these N wells**) to save the description.

Three aids shorten the work.

- The **Dilution calculator** converts a sample volume, a diluent volume and a number of serial steps into a dilution factor and writes it to the chosen wells.
- **Standards from a common layout** offers four usual positions of the standards: columns 1 and 2 side by side with the blank in row A, the same with the top standard in row A, columns 1 and 2 in vertical pairs, and rows A and B in vertical pairs. **Show on the map** previews the layout in dashed outline; **Accept the suggestion** applies it.
- **Plate map from file names or a layout file** offers **Use names from the files**, which reads the labels typed at the cytometer, and **Import a layout file**, which reads a CSV or XLSX table. The table can have one row per well or be a grid of 8 by 12 labels. After an import, the program shows how each column heading was matched to a field, so that a column read wrongly can be corrected before the map is accepted. **Export the layout** writes the present map as a file for the next plate.

A layout table with one row per well can use these column headings, among others: well, type, name, level, group, matrix, dilution, replicate, set, expected, tolerance and note. A dilution may be written as 10, 1:10, 1/10, 10x or 1 to 10.

**Controls.** For a control of known concentration, enter each target in the layout column `expected`, for example `IL-6=450`, and its unit in `expected_unit`; without a unit the panel unit is used. The workbook gives the recovery of a quantifiable control, rounded to a whole percentage. A recovery outside the tolerance (30% by default) or a bound that proves it is outside creates a review item.

**How numbers are read.** The plate map and panel use the following convention. The Assistant also considers the surrounding text when reading numbers. Groups of exactly three digits separated by a comma, a space or an apostrophe are thousands, so `1,000` is one thousand. A comma followed by a single digit, or a comma after a leading zero, is a decimal comma, so `1,5` is one and a half and `0,125` is one eighth. An entry that could be read in two ways, such as `1,00`, is refused with a request to write the number without separators.

**What the program decides.** Wells that agree in type, name, group, sample matrix, dilution, standard level and calibration set are treated as replicates and numbered automatically. Samples and controls without a name are never treated as replicates of one another. In a layout file a positive dilution below 1, such as 0.1, is read as its inverse, and a review item names the wells. In the form enter the factor, here 10.

**What is left to the operator.** The content of every well. The program cannot tell from the files how a sample was diluted or what a label means.

### 7.2 Channels

**What the tab shows.** The tab lists the channel chosen for forward scatter, side scatter, classification, reporter and time. Under each choice stand the reason, for example "Chosen because the detector usually reads APC; pulse area; 9 narrow peaks in the data, as expected for bead identities", and the next best candidate.

**What the program decides.** It chooses the channels from their names, from the stain labels and from the data.

**What is left to the operator.** Change a channel only if the cytometer named its detectors differently. When the choice is uncertain, a review item asks for a check against the configuration of the instrument. Changing a channel redraws every plot from the new channel.

### 7.3 Panel

![The Panel tab with the description of what the files show, the three ways to describe a panel, the bead ladder and the table of analytes](img/03-panel.png)

*Figure 4. The Panel tab of the demonstration plate in the mode Build a mix. The box What the files show states that the files hold two bead sizes with six and seven classification peaks, 13 analytes in all, and that the chosen panel fits. Below it stand the bead ladder and the table of analytes and top standard concentrations.*

**What the tab shows.** The box **What the files show** describes the raw files before any panel is chosen: how many bead sizes, how many classification peaks in each, and how many panels of the library fit this pattern. For a single-analyte kit it reads, for example, "The files show one bead size with a single classification peak."

**What to do.** Describe the panel in one of three ways.

- **From the library** takes the bead codes and analytes of a common kit. Some entries also supply top concentrations. Check or replace them against the certificate of the lot.
- **One analyte** is a short form for a single-analyte kit: analyte, bead code, top standard and name of the panel (Figure 5). The bead code can be left at "Not known yet"; the analyte is then kept, and the gates and curves wait until the code is entered.
- **Build a mix** shows the ladder of the small beads (A4 to A10) and the large beads (B2 to B9). Click the beads that the kit contains and enter the analyte and the top standard of each in the table.

Then complete the series and the lot.

- Choose the **Unit of the standards** (pg/mL, ng/mL, µg/mL or U/mL), the number of **Standard levels, blank included** (usually 8) and the **Dilution step between levels** (usually 4). When the series does not follow one constant step, tick **Give the concentration of every standard level instead of a top concentration and a step** and enter every level.
- **Paste from the certificate** accepts the lines of analyte and top concentration copied from the certificate of analysis and matches them to the beads by name.
- Compare the top concentrations with the certificate of the lot, tick **These top concentrations are confirmed for the lot of this kit**, and choose **Use this panel for the plate**.

**Import a panel file** reads a panel saved earlier, and **Save the panel as a file** writes the panel as a YAML file, a plain text format, for the next plate of the same kit lot.

![The Panel tab in the mode One analyte for a simulated single-analyte kit](img/18-panel-one-analyte.png)

*Figure 5. The Panel tab in the mode One analyte, for a simulated plate of a single-analyte kit. The files show one bead size with a single classification peak, and two panels of the library fit. The form holds the analyte (IL-6), the bead code (B4), the top standard, the unit, the number of levels and the dilution step.*

**What the program decides.** It marks compatible panels “fits the files”. For a panel with missing codes the check relies on counts and size classes. It converts concentrations between pg/mL, ng/mL and µg/mL. There is no conversion to or from U/mL.

**What is left to the operator.** The bead code of a single peak cannot be told from the files, because one peak has no spacing to compare. In a small custom mix the spacing often fits several sets of codes. The codes therefore come from the kit, never from a guess. The top concentrations and their confirmation against the certificate are always the operator's responsibility; a review item asks for confirmation once at least one coded bead has a top concentration.

## 8. Step 2: Gates

Two gates isolate each bead population: an oval on forward against side scatter for the size class, and a band on the classification signal for the identity. The Gates step shows both, for the whole plate and for single wells.

### 8.1 Plate mode: the contact sheet

![The Gates step in Plate mode with the contact sheet of all 96 wells](img/04-gates-plate.png)

*Figure 6. The Gates step in Plate mode on the demonstration plate. The contact sheet shows all 96 wells on the same scatter axes. The strip Needs a look names wells F7, G4 and B10; well F7 is framed, and its small plot carries the note "5.3K out" for the events outside the ovals.*

**What the page shows.** The contact sheet shows the scatter plot of every well on identical axes, so that a displaced cluster or a drift across the plate is seen at a glance. **Scatter** and **Classification** switch the small plots between the ovals and the bands. The strip **Needs a look** shows one item per flagged well, omitting notes. If space runs out, follow the link to **To review** for the rest. Wells with items are framed and marked with the diamond or the circle. The counter, for example "0 of 96 wells inspected", follows the inspection.

**What to do.** Scan the sheet once. Open a well by clicking it, by pressing Enter for the selected well when no control has focus, or with the button in the guidance line.

The **Tightness** slider sets how closely the plate ovals outline the dense core of each cluster. Lower values draw a wider oval. While the slider moves, the line beside it previews the median number of beads per well in the ovals, for example "4,599 beads per well in the ovals" at the default of 0.20. Check the fit on the plate at hand.

### 8.2 Well mode

**What the page shows.** At the left stands the scatter plot of the well with its ovals, the number of events in each oval, and a line that says how each oval was placed: "Follows this well's cluster", "Uses the plate oval", "Fitted to this well's beads", "Placed by hand" or "Not placed". **This well** and **All wells overlaid** choose the events shown. At the right stand, for each size class, the classification histogram with its bands and a plot of classification against reporter, in which every bead identity forms one horizontal row. Below them stands the reporter distribution of the selected analyte with its signal, its 95% interval, the number of beads and the coefficient of variation.

**What to do.**

- Drag an oval to move it, and drag its ends to stretch or turn it. Arrow keys nudge an oval that has the keyboard focus. Drag a band edge to move it. With **This well** selected, changes apply only to that well. With **All wells overlaid** selected, moving an oval or band changes the plate setting after confirmation. Check the line beside the title.
- Drag across a histogram to highlight those beads in the other plots.
- **Fit the ovals to the beads of F7 only** (the name of the well changes) fits the ovals to the clusters of this well. **Use the plate ovals in F7** returns the well to the plate ovals.
- **Pin for comparison** keeps the well visible beside another well.
- Press Space, or choose **Mark inspected, next well**, to step through the wells. Press Escape to return to the contact sheet.
- To copy the ovals of one well to several wells, Shift-click the destination wells on the contact sheet, open the source well and choose **Use this gate for the selected wells**.

### 8.3 Worked example: the displaced well F7

In the demonstration plate, both bead clusters of well F7 lie away from the plate ovals. The guidance line reads "The ovals follow the bead clusters in 95 of 96 wells. Well F7 needs your decision: fit the oval to the cluster, or keep it."

![Well F7 in Well mode, with both clusters outside the plate ovals and the review item open](img/05-gates-well.png)

*Figure 7. Well F7 before the fit. The plate ovals hold 17 and 5 of 6,274 events, and the labels "Cluster A lies here" and "Cluster B lies here" mark the clusters. The review item at the left explains the finding and offers the actions.*

1. Choose **Open F7**, or open the item "Well F7: the bead clusters lie away from the ovals" in **To review**. The item states where each cluster lies and what can be done.
2. Choose **Show “Fit the ovals to the clusters of F7” first**. The proposed ovals are drawn as dashed outlines. Nothing has changed yet.
3. Choose **Fit the ovals to the clusters of F7**. The ovals now enclose both clusters, and the bar under the guidance line reports the effect.

![Well F7 after the fit, with the ovals on the clusters and the bar that reports the changed results](img/06-gates-fitted.png)

*Figure 8. Well F7 after the fit. The fitted ovals hold 1,945 small beads and 2,641 large beads, the plate ovals remain visible as dashed outlines, and every analyte forms one compact row in the plots of classification against reporter. The bar reports that 23 results in other wells changed and that the limit of detection of IL-2 moved from 0.502 to 0.512 pg/mL.*

The other choice in the item, **Keep the plate position**, opens a note field. Choose **Keep as it is** to record a decision to leave the ovals where they are, for a well that is not usable. After fitting the ovals as in Figure 8, the guidance line reads "Both ovals sit on their clusters in 96 of 96 wells and every bead identity has its band."

### 8.4 When a bead identity is uncertain: the status "withheld"

The classification check looks for confusion between beads of the same size class. This happens when the classification signal of a well is shifted, drifts during the acquisition, or widens, so that beads of one identity fall into the band of a neighbour. The program compares every well with the plate. When the check finds a change with enough evidence and estimates that more than 10% of the events in a band come from other beads, or that this mixing changes the median reporter signal by more than 10%, it **withholds** the affected concentrations. The table shows “withheld”. No concentration is exported for that well and analyte, and a withheld standard is left out of the affected curve. The item in **To review** needs a decision.

The demonstration plate has no such well. Figure 9 and Figure 10 show a second simulated plate in which the classification signal of well C5 was shifted by 45%.

![Well C5 of a simulated plate with a shifted classification signal, and the review item about uncertain bead identities](img/19-identity-uncertain.png)

*Figure 9. A simulated plate in which the classification signal of well C5 is shifted by 45%. The ovals sit on their clusters, but in the plots at the right the peaks lie above their bands. The review item "Well C5: bead identities uncertain, classification signal shifted +45%" states, for the affected bands, the share of events that may come from other beads.*

![The Results step of the same plate, with the notice that the selected result is withheld](img/20-results-withheld.png)

*Figure 10. The Results step of the same plate, showing single wells. For well C5 and IL-4, the notice above the table and the chain of evidence show "withheld" with the explanation and the button Open C5 on Gates. The guidance line counts 8 results withheld because the bead identity is uncertain.*

**What to do.** Open the well on Gates and inspect the peaks against the bands. The item offers three actions: **Show “Fit ovals and bands to C5” first** previews the fit; **Fit ovals and bands to C5** moves the bands with the shifted peaks; **Keep the plate bands** followed by **Keep as it is** records that the assignment was inspected and is kept. After any fit or manual change, the program checks the counts, the identities and the reporter signals of every bead in the well again. If the evidence stays uncertain, for example because the signal changed during the acquisition and no single set of bands fits, the result stays withheld.

### 8.5 What the program decides and what it leaves to the operator

**The program decides** the position and shape of the plate ovals, how far each oval follows the cluster of its well, the assignment of the classification peaks to the bead codes of the panel, and the edges of every band. A gate placed by hand stays in use until replaced or cleared, for example by a change of channels.

**The operator decides** whether a displaced well is fitted or kept, whether an uncertain identity is accepted, and whether the tightness suits the plate. When the assignment of peaks to bead codes is uncertain or unusual, an item asks for a decision or a confirmation; compare the bead codes of the panel with the manual of the kit before answering.

## 9. Step 3: Signals

For each bead identity in each well, the program reports one reporter signal. The Signals step shows these signals with the distributions they come from.

![The Signals step with the reporter distributions of IL-2, the control for the split well G4, the plate heat map and the traces in the order of acquisition](img/07-signals.png)

*Figure 11. The Signals step for IL-2 (bead A4) with well G4 selected. The standards form a staircase from the blank (C0) at the bottom to the top standard (C7). The box above the distributions reports the two populations of G4 and offers the choice of population. At the right stand the plate heat map and the traces in the order of acquisition.*

### 9.1 What the page shows

- **Reporter distributions.** Every standard level is one row, the blank at the bottom, followed by one row per sample group and dilution. Each curve is one well, the tick marks the reported signal, and beads outside the main population are drawn lighter. Click a group to open its wells.
- **Plate.** The heat map colours the 96 wells by one of four measures: **Signal** (the reported signal), **Beads** (the number of beads in the band), **CV** (the robust coefficient of variation of the beads, a measure of spread, in percent) and **Change** (the change of the signal between the first and the second half of the acquisition, in percent).
- **In the order of acquisition.** Three traces follow the bead count, the scatter position and the classification level from the first well acquired to the last. A clog, an air bubble or a change of the fluidics can appear as a step or a spike.
- The line above the plots states the statistic in use, by default "Signal of each well: median of the main population."

### 9.2 What the program decides and what it leaves to the operator

**The program uses** the chosen statistic. The following rules describe the defaults. The main population consists of the beads within log10(3.2) of the median of all gated beads on the transformed reporter scale (approximately 3.2-fold at high signals), and the signal is the median of the main population. For a sufficiently broad distribution with a positive median and at least 50 beads in the main population, the peak of the density can be reported instead. The program also decides whether a signal is reportable: at least 30 beads must contribute, by default. Below that minimum the bead count and the signal stay visible, but no concentration is reported.

**The operator decides** which population counts when the beads of a well split in two, and whether a well with few beads is acquired again.

### 9.3 Worked example: the split population in G4

In well G4 of the demonstration plate, the beads of every analyte form two reporter populations. The box above the distributions reads "G4: two populations, the smaller holds 39%." The review item adds the numbers for IL-2: 61% of the beads read near 257 and 39% near 1,257. Such a split can come from carry-over from the well acquired before, from aggregates, or from two liquids that mixed.

1. Open the item "Well G4: the beads split into two populations", or choose **Open G4** in the guidance line.
2. Compare the two populations with the replicate well G3, which is one click away in the chain of evidence, and with the well acquired before.
3. Choose the population. Above the distributions, **Main**, **Lower group**, **Upper group** and **All beads** set the population for the analyte shown, and **Main for all split analytes of G4** applies the current choice to all split analytes of the well. Its label follows the choice. For the analytes listed together, the review item offers **Use the lower group**, **Use the upper group**, **Use all beads** and **Keep the main population**.

Until a choice is made, the main population is reported. Choosing **Keep the main population** opens a field for an optional note; **Keep as it is** then records the decision.

### 9.4 Worked example: the well with too few beads, B10

Well B10 of the demonstration plate holds only 248 events. The item "Well B10: fewer than 30 beads" is worth a look and reads: "13 analytes (IL-2, IL-4, IL-5, IL-13 and 9 more) of well B10 have fewer than 30 beads (between 7 and 19), so their concentrations are not reported."

![The Signals step with the heat map of bead counts and well B10 selected](img/13-signals-few-beads.png)

*Figure 12. The Signals step with the measure Beads. Well B10 holds 12 beads of IL-2 where the other wells hold several hundred. The chain of evidence at the bottom shows the signal of these 12 beads (293) and, under Concentration, "No value" and "Not reportable".*

Nothing in the software repairs a well with too few beads. Acquire the well again if liquid is left. Otherwise choose **Keep as it is**, enter a note that says why and choose **Keep as it is** again to record that the well was seen. In the results, the replicate mean of the sample then rests on the other well and is marked "1 of 2 wells" (section 11.2).

## 10. Step 4: Curves

The Curves step fits one standard curve per analyte and calibration set, shows the limits derived from it, and lets the operator examine single standard wells.

### 10.1 What the page shows

**All analytes** shows every curve as a small plot on identical logarithmic axes, with the quantifiable range shaded and the model (4PL or 5PL) named. **One analyte** shows a single curve in detail.

![The Curves step with one analyte in detail and the comparison of the curve with and without standard well D2](img/08-curves.png)

*Figure 13. One analyte in detail: IL-2 (bead A4) on the demonstration plate before the decision on standard well D2. The solid curve includes D2 and the dashed curve shows the fit without it. Vertical dashed lines mark the LOD (0.502 pg/mL), the LLOQ (156 pg/mL) and the ULOQ (2,500 pg/mL). The card at the right gives the nominal concentration of D2, its signal, its back-calculated concentration, its recovery (316%) and its influence.*

In the detailed plot, filled circles are standards in the curve and open circles are standards left out. The grey band is the 95% confidence band of the curve. The shaded region is the quantifiable range. Ticks at the right edge are the signals of the samples, ticks at the bottom their concentrations, and the coloured path is the read-off of the selected well. The line above the plot states the quality of the curve: **Good fit**, **Check this curve** or **No usable curve**. A pending decision can replace this wording, as in Figure 13.

The column at the right holds three things.

- **Model.** The model in use and the reason, for example "Four-parameter model: the fifth parameter does not improve the fit beyond chance (F test, p = 0.69)." The buttons **Automatic**, **4PL** and **5PL** select a model. Apply it to this analyte or to all analytes. A request for **5PL** can still give **4PL** if there are too few levels or the weights are unstable. **Advanced: weighting of the fit** opens the choice of weighting.
- **The card of the selected standard well.** Nominal concentration, signal, back-calculated concentration, recovery (back-calculated divided by nominal, in percent), influence when available (the largest change of a quantifiable sample or control concentration when the well is omitted or an excluded well is added back) and whether the well is in the curve.
- **Standards.** A table of every standard well with level, nominal concentration, signal and recovery.

### 10.2 What the program decides and what it leaves to the operator

**The program decides** the model. With the setting **Automatic** it fits the four-parameter logistic curve and, when at least six distinct positive standard levels are usable, also the five-parameter one, and it takes the five-parameter curve only when an F test shows that the fifth parameter improves the fit beyond chance (p < 0.05). It decides the limits from the recovery of the standards and from the agreement of replicate wells, and it judges the quality of each curve. A curve needs at least four distinct positive standard levels and five usable wells in all, which can include the blank.

**The operator decides** whether a standard well stays in the curve. A usable standard that reads out of line stays in the fit until the operator decides. When a second fit is possible, the program shows the curve with and without it. A missing signal, too few contributing beads, uncertain identity or poor capture after a gate change can exclude a point automatically.

### 10.3 Worked example: the standard D2 that reads out of line

On the demonstration plate the guidance line reads "Decide first on standard well D2: it reads out of line. With it in the fit, 0 of 13 curves are well determined; without it, all 13 are." Well D2 is a replicate of standard level C3. The review item explains that it reads out of line for all 13 analytes and gives an example in which it reads like 3.8 times its nominal concentration on the curve fitted without it, and adds: "A well pipetted with the wrong standard, or exchanged with another well, reads like this." A defect that affects every analyte of one well points to the pipetting of that well and not to a gate.

1. Choose **Compare with and without D2** in the guidance line. The detailed plot shows the solid curve with D2 and the dashed curve without it (Figure 13).
2. Read the effect. The item states which ranges would change, for example the range of IL-2 from levels C4 to C6 with D2 to levels C2 to C6 without it, and that sample concentrations within the quantifiable range change by at most 26%.
3. Decide. In the review item, **Leave D2 out of every curve** immediately removes the well from all 13 curves, and **Keep it in the curves** followed by **Keep as it is** records the decision to keep it. On the card of the well, **Leave D2 out …** asks "Why should this well be left out?", offers three reasons (the first preselected) and a field for another reason, and then leaves the well out of the curve of one analyte or of all curves.

![The Curves step with all 13 curves after standard well D2 was left out](img/14-curves-all.png)

*Figure 14. All analytes after well D2 was left out of every curve. The guidance line reads "All 13 curves are well determined." Twelve curves use the four-parameter model and the curve of IL-17A the five-parameter model. The bar reports that 893 results in other wells changed.*

A standard that was left out stays visible as an open circle, and its card states the reason and offers **Put D2 back into the IL-2 curve** and **Put D2 back into every curve**. When **Put D2 back into every curve** is chosen, a dialogue first lists the results that would change, with their values before and after; the same button in the dialogue confirms the change, and **Cancel** leaves everything as it is.

## 11. Step 5: Results

The Results step shows the concentration of every sample and analyte.

![The Results step with the table of replicate means adjusted for dilution](img/09-results.png)

*Figure 15. The Results table of the demonstration plate before the decision on standard well D2, adjusted for dilution and summarised as replicate means. The guidance line counts the results in each status and adds that the numbers change with the decision on D2. Under each value, a track shows where it lies against the quantifiable range.*

### 11.1 What the page shows

The guidance line counts the results in each status, for example "Of 520 replicate means, 221 are quantifiable, 116 detected below the quantifiable range, 122 below the limit of detection, 34 above the quantifiable range and 27 not reportable." The toolbar sets the view.

- **Table** or **Plots**. The plots show every analyte by group; click a plot to enlarge it beside a plot of the same samples against the dilution factor.
- **In the well** or **Adjusted for dilution**. The concentration in the well is what the curve gives for the liquid that was pipetted. The adjusted concentration is that value times the dilution factor, the concentration in the original sample.
- **Replicate means** or **Wells** in the table. Replicate means combine wells of a sample or control. **Wells** shows the individual sample and control wells. Plots use replicate summaries.
- For panels in mass units, **Unit** converts the displayed concentrations (values, bounds, axes of the curves and tables of the standards) between pg/mL, ng/mL and µg/mL. The fitted measurements stay stored in the unit of the panel.

Clicking a result cell selects the analyte and the first well of the row and updates the chain of evidence. Use the well buttons in the chain to inspect the other replicates. Cells copied from the table carry the basis and the unit.

### 11.2 Every mark and status

Each result has one status. The table below gives the wording of the page, the mark in the table, and the meaning.

| Mark in the table | Status | Meaning |
|---|---|---|
| A plain number, for example `656` | Quantifiable | The concentration lies within the quantifiable range, starting at the LLOQ. An individual well must be below the ULOQ. A replicate mean may equal it. |
| A number with a dagger, for example `9.42†` | Detected, below the quantifiable range | The signal reaches or exceeds the detection threshold, but the concentration lies below the LLOQ. The analyte is probably present. The number is shown for information and is too uncertain for precise comparisons. |
| `< x`, for example `< 8.82` | Below the limit of detection | The signal cannot be told from the blank. The value x is the upper reporting bound. Do not substitute zero for the result. |
| `> x`, for example `> 20,000` | Above the quantifiable range | The value x is the lower reporting bound. Look for a quantifiable result at a higher dilution of the same sample, or dilute further and repeat. A bound alone cannot tell which dilution is needed. |
| A dash, `–` | Not reportable | Fewer beads than the minimum (30 by default) gave the signal, the signal is missing, the analyte has no usable curve, or capture needs checking after a gate change. The cell shows a dash; the chain of evidence shows "No value" and "Not reportable", and the status column of the exports reads `not reportable`. Any measured signal is still shown on Signals. In the count of replicate means, this status also covers a sample whose replicate wells could not be combined. |
| `withheld` | Withheld: the bead identity is uncertain | The classification signal of the well leaves the identity of the bead in doubt (section 8.4). No concentration is given for that well and analyte until the uncertainty is resolved. Fitting alone may leave the result withheld. The status column of the exports reads `identity uncertain`. |
| A number without a mark, or a dash | Limits unavailable | The limit of detection or the quantifiable range could not be determined for this curve. An estimate read from the curve can still be shown, in grey like every result that is not quantifiable; it is not a quantified concentration. The chain of evidence states the status, the workbook marks such a value `(no limits)` and the report marks it ‡, and the status column of the exports reads `limits unavailable`. |

Bounds are multiplied by the dilution factor like numbers. A result below the LOD at a dilution of 1:20 is therefore reported, adjusted for dilution, as below 20 times the LOD, and the same analyte shows a different bound at each dilution.

For a sample or a control, with a usable curve and a positive ULOQ, the bound `> x` also applies when the signal, or the upper end of its interval, reaches the lowest signal measured among the included wells at the highest standard concentration used in the fit. This guards against reporting a number on the upper plateau of the curve.

Where a plotting scale is available, a **track** shows the result against the quantifiable range. The range is shaded when known. Hatching marks the region below the range for a low result, and an arrowhead marks a high result.

**Marks of replicate means.**

| Mark | Meaning |
|---|---|
| `1 of 2 wells` | The mean rests on fewer wells than the sample has. One of two replicate wells contributed; the other was, for example, not reportable or withheld. Both wells are at the same dilution. Choose the cell and inspect both wells in the chain to see which contributed. |
| Two values joined by a slash, for example `13.1† / < 8.20` | The replicate wells disagree in kind: one gave a number and the other a bound, or the bounds lie on opposite sides. No mean is calculated, and both results are shown. |
| A count with a limit, for example `1 of 2 < LOD` | No mean could be given, and the stated number of the replicate wells lies beyond that limit. The count appears only if no number, bound or pair can be displayed. Inspect the wells in the chain. |

With the default settings, when numbers outnumber bounds the program takes the geometric mean of the numbers. When bounds on one side outnumber numbers, it gives the bound. A tie or bounds on opposite sides prevent combination. An unavailable limit with a missing estimate or a bound also prevents combination. Bounds are never averaged with numbers.

![The Results table after the four decisions, with the marks of replicate means](img/21-results-marks.png)

*Figure 16. The Results table of the demonstration plate after the four decisions. The row of Donor 03 at 1:2 is marked "1 of 2 wells" in every column, because its second well, B10, has too few beads. Other cells show daggers, bounds and pairs of results joined by a slash.*

### 11.3 Samples at several dilutions

The same sample measured at two dilutions should give the same adjusted concentration. In the enlarged plot of an analyte, the panel **Samples at several dilutions** joins the quantifiable values of each sample; a level line means that the dilutions agree. When the adjusted concentrations of a sample differ by more than 1.5-fold and their intervals do not overlap, a review item normally reports disagreement and no combined value is given. Once intervals have been computed, a missing endpoint can also count as disagreement. A plate-wide dilution effect replaces the individual warnings and prevents combination. When the higher dilution reads clearly higher, the sample matrix probably disturbs the assay at the lower dilution, or the wells were exchanged; check the plate map first.

![The Results step in the Plots view with the plot of IL-6 enlarged](img/16-results-plots.png)

*Figure 17. The Plots view with IL-6 enlarged, adjusted for dilution. Filled circles are quantifiable values, open circles are values detected below the range, and the angle marks are bounds. The bars at the right edge of the left plot show the quantifiable range at each dilution. The panel at the right reports that no sample lies inside the range at two dilutions, so that agreement cannot be judged for this analyte.*

### 11.4 What the program decides and what it leaves to the operator

**The program decides** the status of every result from the limits of its curve, combines replicates, compares dilutions, and can suggest a repeat dilution when a valid range exists and the usable results are all high, or all low with some detection and room to dilute less.

**The operator decides** what to report. A value with a dagger is not a measured concentration, a bound is not a number, and the 95% interval of a concentration contains the uncertainty of the curve and the variation between wells but not an error in the top concentration, in the dilution or in the plate map.

## 12. Export

Choose **Export** in the top bar.

![The Export dialogue with the list of files and figures](img/10-export.png)

*Figure 18. The Export dialogue. A line at the top states how many items are still open in To review; export is possible anyway, and the report lists them. The name of the operator can be saved for the report. Below stand the data files and the three figures.*

The workbook and tidy table give sample and control concentrations both in the well and adjusted for dilution. Each graphing file uses one basis. Below the LOD and above the ULOQ the result is a bound. Detected values below the LLOQ can retain a number. Download names begin with a file-safe form of the session name.

| Entry in the dialogue | File | Content |
|---|---|---|
| **Results workbook** | `results.xlsx` | Sheets "Read me", "Results (adjusted for dilution)", "Results (in the well)", "Every well", "Standard curves", "Standards", "Quality" (the review items), "Decisions" (the decision log) and "Settings" (with the checksums of the raw files read successfully). In the workbook the dagger is written as `(<LLOQ)` and a mean on fewer wells as `(1 of 2)`; the sheet "Read me" explains every mark and colour. |
| **Tidy table** | `results.csv` | One row per well and analyte, for statistics programs such as R or Python: well, type, sample, group, matrix, dilution, replicate, analyte, bead, unit, bead count, signal with its interval, both concentrations with their 95% intervals, the columns `censoring`, `in_well_bound` and `adjusted_bound` for bounds, the limits and the status. A censored result has no number. |
| **Table for graphing, adjusted** and **Table for graphing, in the well** | `results for graphing, adjusted for dilution.csv`, `results for graphing, in the well.csv` | One row per replicate group of a sample or control, with separate rows for different groups, matrices, dilutions or calibration sets, and one column per analyte and replicate well, for graphing software. Censored results are empty cells. The first column names the basis. |
| **Report** | `report.html` | One self-contained page: summary, review items, concentrations, standard curves with limits and recoveries, the gates of every well, the decision log, a methods paragraph, the use of the Assistant, and the successfully read raw file names with their checksums. It opens in any browser and prints to PDF. |
| **Session file** | `session.json` | The saved analysis settings and decisions. Reproduction requires the same raw files, compatible software and the same resampling count. The count is not saved in this file. |
| **Plate layout** and **Panel** | `plate layout.csv`, `panel.yaml` | The plate map and the panel, to reuse on the next plate or with the same kit lot. |
| **Everything** | `results.zip` | The main files and a description. The program also tries to include the layout, panel, curves (SVG and PDF), gates (PNG and PDF) and contact sheet (PNG). Download **Results by analyte** separately. |

Under **Figures**, **All standard curves**, **Gates of every well** and **Results by analyte** can be downloaded as SVG, PDF or PNG.

**Use of the Assistant.** The report and the sheet "Read me" of the workbook say whether the Assistant was used. If requests went outside the laboratory's own network, they give the number sent to each kind of outside provider and state that sample and group names were replaced by codes. If all requests stayed on this computer or the laboratory's own network, they say so. The source "assistant" in the decision log identifies a change the operator accepted.

### 12.1 Citing the settings in a methods section

The section "Methods" of the report is a paragraph generated from the settings that were actually used in the session: the channels, the tightness and margin of the ovals, the statistic of the signal and the minimum number of beads, the curve model and weighting, the definition of the limits, the way replicates were combined, and the panel with its top concentrations. Check its wording against the decision log, particularly for manual gates, omitted standards and any fallback from the selected settings. Use it as the basis of the methods text of a manuscript, and state the following beside it.

- The name and version of the software: LegendPlex Analyzer, version 0.1.0, Stanic Lab.
- Every setting that differs from its default. The sheet "Settings" of the workbook lists the settings that were used.
- The standard wells that were left out, with the reasons, and any population or gate chosen by hand, which the decision log lists.
- Whether results below the LLOQ and bounds were included in the statistics, and how.

A paragraph for the default settings, with literature references, is given at the end of [Methods and Validation](METHODS-AND-VALIDATION.md).

### 12.2 Analysis without the browser

The source edition can run the same analysis from the command line, for example to repeat an analysis on another computer:

```
./run.sh run FOLDER [--panel panel.yaml] [--layout layout.csv] [--edits edits.jsonl] [--out RESULTS] [--bootstrap 1000]
```

On Windows, `run.bat` is used in the same way. Without `--panel` and `--layout`, the program tries the first matching panel and layout files as in section 4. The optional edits file holds one change per line, applied in order. The command computes the complete analysis with the same review items as the interactive program, prints the titles of unresolved items other than notes, and writes `analysis.json`, `review.json`, `session.json` and `results.csv` into the results folder (by default a folder `results` inside the folder of the raw files). The command also attempts to write `results.xlsx`. Check that the workbook was created. The server can reopen the session through its `session_file` interface. The Start page has no separate file picker for it. Record any nondefault `--bootstrap` count separately. The command `./run.sh demo FOLDER` writes the files of a simulated plate into a folder.

## 13. Review items and decisions

Everything that deserves attention is collected in the list **To review**. Each item states what was seen, why it matters and what can be done, and offers buttons for any available actions.

| Mark | Wording | Meaning |
|---|---|---|
| Filled diamond | **Needs a decision** | A result is in question until the operator decides. Examples: clusters away from the ovals, a split population, a standard out of line, an uncertain bead identity. |
| Open circle | **Worth a look** | A result may be affected. Examples: fewer beads than the minimum, replicates that disagree, a curve that needs checking, unconfirmed top concentrations. |
| Listed under **Notes** | A note | An observation that changes no result, for example files that were set aside. |

An item is resolved in one of two ways. An action that changes the analysis, such as fitting the ovals or leaving a standard out, can remove the cause of an item or record a resolution. A decision to keep things as they are (**Keep as it is**, **Keep the plate position**, **Keep the main population**, **Keep it in the curves**) records that the item was seen; a note can be added, for example why it is kept.

![The list To review with no open item and the list of resolved items](img/15-review-resolved.png)

*Figure 19. The list To review after the four decisions on the demonstration plate. The tab counts no open item. The resolved item of well B10 is open and shows the decision, who made it and when, the note, and the button Open the decision again.*

Items that still apply appear under **Resolved** with the decision, the person, the time and the note. **Open the decision again** returns an item to the open list. If the evidence recorded for a resolved item changes, the item opens again by itself. Replacing a raw file prevents normal reopening of the saved session.

Open items never block an export. The report lists them, so that a reader can see what was not decided.

**The decision log.** Every change to an analysis is recorded with its time, its source (operator, Assistant, a file that was read) and, where supplied, the author and reason. The log includes the automatic steps at opening, such as the channels chosen and the panel read from a file. It appears in the sheet "Decisions" of the workbook and in the section "Decision log" of the report.

### 13.1 Common review items and what to do

The table lists the items that occur most often, with their usual causes at the bench. The wording of an item in the program names the well, the sample or the analyte concerned.

| Item | Usual causes | What to do |
|---|---|---|
| Confirm top concentrations | The top concentrations were not yet compared with the certificate. | Compare them on the Panel tab and tick the confirmation box. |
| Files record no well positions | No keyword gives a well and too many file positions are missing or repeated. | Check the placement against the labels. If wrong, name copies by well and reopen the folder. A layout describes the wells without moving the files. |
| Clusters lie away from the ovals | An air bubble, a change of pressure or flow, or a partial clog moved the scatter of one well. | Preview the fit, then fit the ovals to the well, and check that the classification peaks are still in their bands. |
| Bead identities uncertain | The classification signal of a well is shifted or drifted, or the assignment of the peaks to the bead codes is ambiguous for the plate. | Inspect the peaks on Gates. Fit ovals and bands to the well, or compare the bead codes of the panel with the manual of the kit. |
| Classification peaks overlap | Two beads of the panel lie very close on the classification channel. | Check the bead codes of the panel. Codes this close are not usually combined in one kit. |
| Fewer beads than the minimum | Beads were lost during washing, the acquisition was short, or the beads were not resuspended. | Look at the number of events. Acquire the well again if liquid is left. |
| Beads split into two populations | Carry-over from the well acquired before, two liquids mixed, or a change during the acquisition. | Compare the two populations with the previous well and with the replicate, then choose the population. |
| Signal changed during acquisition | The fluidics were unstable while the well was read. | Look at the traces in the order of acquisition. Acquire the well again if possible. |
| Detector saturated | The reporter detector was set too high for the top standards. | Treat results near the top of the curve as uncertain. Lower the detector setting for the next plate. |
| Standard well out of order or out of line | The well received another level or too little liquid. If only one analyte is affected, the cause is more likely the gate or band of that bead. | Compare with its replicate and its neighbours. Leave it out only for a reason that can be stated. |
| Plate map may be turned or mirrored | The standards read in the wrong order across the plate. | Check the orientation of the plate map. The program offers the remapping and never applies it by itself. |
| Curve needs checking | Few usable levels, a short quantifiable range, or standards that scatter around the curve. | Read the reason on the Curves step and inspect the standards table. |
| Replicates disagree | Pipetting, uneven washing, or particles in the sample. | Look at both distributions on Signals before using the mean. |
| Dilutions of a sample disagree | Interference by the sample matrix at the lower dilution, exchanged wells, or a wrong dilution factor in the plate map. | Check the plate map first. Report the dilutions separately. |
| Most samples above the curve | The samples are too concentrated for the dilution used. | Repeat at a higher dilution. |
| Control outside its tolerance | The recovery of a control of known concentration lies outside the accepted range. | Check the expected value and its unit, then the curve of that analyte. |

## 14. Saving, sessions, reopening and undo

### 14.1 Where things are stored

A session is one plate under analysis. It is saved after every change; there is no Save button.

| What | Where |
|---|---|
| Sessions | `LegendPlexAnalyzer/sessions/<session>/session.json` in the home folder of the user. The option `--sessions`, the environment variable `LEGENDPLEX_ANALYZER_SESSIONS` or the key `sessions_dir` of the settings file choose another folder. |
| Settings, including the settings of the Assistant and any access keys | `config.yaml` in `%APPDATA%\legendplex-analyzer` on Windows and in `~/.config/legendplex-analyzer` elsewhere by default. Outside Windows, `XDG_CONFIG_HOME` can replace the `.config` folder. `LEGENDPLEX_ANALYZER_CONFIG` overrides the whole settings folder. Check the file permissions, particularly on Windows. |
| Files dropped into the browser, and the files of the demonstration plate | Inside the session folder. |
| Design documents attached to the Assistant | As extracted, unencrypted copies in the subfolder `documents` of the session folder. |

The session file holds the settings, the decisions, the gates as explicit numbers and the SHA-256 checksum of every raw file read successfully. It holds no event data. Raw files are opened read-only and never modified, and nothing is written into the application folder. Keep the original raw files, and back up the sessions folder and the settings folder privately.

### 14.2 Reopening a session

When a saved session is opened from disk, its raw files are read again and compared with their recorded checksums. Choosing a session already open in the program resumes it in memory without this check. To reproduce the results, keep the software environment and resampling count the same.

- If the folder of the raw files has moved, the program reports the missing folder. Restore the original path before trying again. The server interface accepts a replacement path, but the Start page has no control for it.
- If a file is missing, or its checksum differs from the recorded one, the session is not opened. Check the named files. Restore the originals or open the present folder as a new analysis.
- A session file written in another session format is refused with a message and is not converted. Open the folder of the raw files again to start the analysis anew; the plate map and the panel can be imported from files exported earlier.

### 14.3 Undo and redo

**Undo** and **Redo** in the top bar step through recorded analysis edits, including edits made on other steps. The program keeps up to 200 undo states in memory and saves up to 50 states in each direction. Inspection marks and removal of attachments are outside this history. The keys are listed in section 19. The bar "results that changed" offers its own **Undo** for the change it reports. A session that is open in two browser windows shows, in the second window, a line that says the session was changed elsewhere and that the view now shows its current state.

## 15. The Assistant

The Assistant is an optional side panel in which a language model works with the operator. It is switched off by default, and the full plate analysis works without it. This section is a summary for the person who uses it. [The Assistant and Privacy](ASSISTANT-AND-PRIVACY.md) explains how to connect a model, what is sent in each mode, and the limits.

The Assistant never changes data by itself. Everything it prepares waits until the operator accepts it, and accepted analysis edits can be undone within the history limits of section 14.3.

### 15.1 Choosing a model

Switch on **Assistant** in the top bar. Without a model the panel reads "No model is set up yet" and offers **Set up a model**. In the settings, choose the **Model service**:

- **Model server (OpenAI-compatible, for example vLLM)**: a language model that runs on this computer or on a server inside or outside the laboratory's network. Enter the **Address of the model server**, for example `http://localhost:8000/v1`.
- **OpenRouter (hosted models on the internet)**: a commercial service; needs an access key. In the packaged application also enter `https://openrouter.ai/api/v1` under **OpenRouter API address**.
- **Codex (command-line program, your own sign-in)** and **Claude Code (command-line program, your own sign-in)**: command-line programs of outside providers, used with the operator's own sign-in. Check whether the account uses a subscription or a metered key.

Then choose **Save and switch on**.

A badge beside the heading **Assistant** indicates how the application classifies the destination: "stays on your network" for a model on this computer or in a private network, "leaves this computer" for every other destination, and "No model connected" before a model is set up.

- **On the own network**, sample names, groups, matrices and panel names are sent as written by default. The settings file can request codes. Plate facts omit paths, session and operator names and notes, but free text and pictures may still identify them.
- **Outside the network**, the application attempts to replace recognised sample names, group names and panel names by codes, and every request waits for **Send this** (section 15.6).

### 15.2 The model check

A model that reads plots well today may read them poorly in another version or with another setting. **Check this model** in the settings measures this. It uses 24 simulated cases with known answers, 12 with defects and 12 clean, and reports what the model found, in four lines: **Rules alone**, **Facts without pictures**, **Facts with pictures** and **Pictures exchanged**. The line under the heading of the panel then reads, for example, "Model check: 10 of 12 defects found, 1 of 12 false alarms. Verdict: can screen gates."

| Verdict | Meaning | Use |
|---|---|---|
| can screen gates | The model found at least 10 of 12 defects with at most 2 false alarms, gave at least 23 valid answers out of 24 and found at least 2 of the 3 defects visible only in the picture. | Its reviews of gates and curves can serve as a second look. The operator still decides. |
| use for explanations only | The model missed at least one screening criterion but gave at least 22 valid answers out of 24 and at most 4 false alarms in 12 clean cases. | Use it to explain results and to prepare entries. Do not rely on its review of gates and curves. |
| not reliable | Any other result on the full set. | Choose another model or another thinking level and check again. |

With 12 cases per class the estimates are imprecise. The check cannot establish reliability on laboratory plates or rank closely matched models.

### 15.3 Asking questions

Type a question into the field **Ask about this view** and choose **Ask**, or choose one of the suggestions below the conversation, such as **Explain the curve of IL-2**, **Summarise the results** or **Suggest dilutions for a repeat**. The facts depend on the task. They can include the selected well and analyte, review items, limits and recoveries. A question about named wells or groups can replace that selection. It never receives raw FCS files. A question such as "Why is this value only a lower bound?" normally calls for an explanation. Check the bar for any prepared entries.

The program checks numbers in an answer against the facts sent, with exceptions such as small whole numbers up to 12. An unmatched number can carry the note “This number does not occur in the facts that were sent for the wells and analytes named in this sentence.” **What was sent** shows requests for live replies. It is absent from restored conversations and direct table readings.

### 15.4 Checking gates and curves from pictures

On Gates and Curves, the Assistant can look at the same plots as the operator. **Check the gates of F7** sends the scatter plot and the classification plots of one well, **Look over the contact sheet** sends the contact sheet, **Check the gates of every well** reviews the contact sheet and then, in parallel, wells with a non-empty type and recorded events, and **Explain the curve of IL-2** sends the plot of the curve. These tasks need a model that reads images. Each finding carries a verdict: **Fine**, **Check**, **Problem** or **Cannot tell**.

When the Assistant proposes a change, for example fitting an oval again or using the other curve model, a card names the change with **Preview**, **Apply** and **Dismiss**. The program computes the effect itself and gives a count when available. **Preview** is optional. A comparison alone has no **Apply** button. The Assistant proposes to leave out a standard well only when the operator has asked for it in words.

### 15.5 Setting up a plate by conversation

On the Plate step, choose **Set up this plate with me**, or describe the plate in plain words, for example "It is an IL-6 kit only", "Columns 1 and 2 are the standards, top at the bottom" or "A3 to A6 were diluted 1:2". The Assistant prepares entries for the forms of the Plate step and asks for what is missing, at most two questions at a time.

![The Plate step with the Assistant open and one prepared entry waiting in the bar above the page](img/11-assistant.png)

*Figure 20. The Assistant on the Plate step. The bar above the page reads "The Assistant prepared 1 entry; nothing is applied yet" and lists the change, a dilution of 1:2 for wells A3 to A6, with its source "you said" and the four replacements it would make. The affected fields are marked in blue. The badge states that the request stays on the network.*

**Sources.** Every prepared value shows where it came from.

| Source tag | Meaning |
|---|---|
| you said | The operator stated this value for this field, well or analyte. |
| confirmed | The operator agreed to a question of the program that listed the field, the value and every affected well. |
| in the form | The value already stood in the form, or the operator typed it there. |
| from the document | A printed reading, with the file name and the page, slide or sheet. |
| from the files | A label typed at the cytometer, a channel that the program detected, or a bead code when exactly one code fits its peak. |
| from the library | A panel of the library that the operator named. |
| usual value | A customary default: 8 standard levels, a step of 1:4, the unit pg/mL. |

A value without such a source is never filled in. It may become a question. Check for omissions even if no question is shown.

**Please check.** The bar marks readings that deserve a second look with **Please check** and shows the original and the reading, for example "0,125 ng/mL read as 0.125 ng/mL = 125 pg/mL". Include the unit with every concentration typed into the conversation.

**Numbers in a message.** The Assistant reads “two point five” as 2.5 and “ten thousand” as 10,000. The expressions `1E+04`, `1e4`, `10^4`, `1 x 10^4` and `1×10⁴` all mean 10,000. The expression `1.5E3` means 1,500. A comma usually groups three digits after a non-zero integer, as in `1,250,000`, but is a decimal mark in `12,25`, `0,125` and `1,2345`. Both `1,234.50` and `1.234,50` mean 1,234.5. The other numbers in the same message matter. In “0,5 and 1.000 and 1,125” the readings are 0.5, 1,000 and 1.125. State the unit, use one convention throughout a message and check each conversion before accepting it.

**Checking an assignment.** A name in a sample well does not establish its group or matrix. Give the well with each dilution and the bead with each analyte. If a kit has a single analyte, the one classification peak cannot identify its code. Give the code from the kit and check the top concentration against its certificate, even when the library lists the analyte.

**Accept, change, dismiss.**

- **Accept all** saves the current entries, including readings from the selected documents. A plain "yes" can accept the unchanged entries when no question is open. If an entry is marked as read from a picture, use the buttons.
- **Change** opens the form, so that a prepared value can be corrected before it is accepted.
- **Dismiss all** clears the waiting entries without changing the plate.

**Keep.** Values prepared from earlier messages are not saved by **Accept all**. They are listed under "Prepared before your last message: still right?", each beside the message that supplied it, and the bar asks, for example, **Keep these 2 values?** Choose **Keep** or **Remove** for each value, or **Keep all** or **Remove all**. A plain “yes” to the current Keep question can keep the listed values together. Check each one first.

**Undo.** **Undo** in the top bar reverses one accepted batch at a time. Accepting the latest values and keeping earlier ones are separate batches. **New conversation** clears the conversation and the waiting entries.

### 15.6 Preview and send, for outside providers

When the model runs outside the own network, every request stops at a preview that shows the application’s request, including any instructions, facts, previous messages, waiting entries and pictures it contains. For a command-line provider this is the input to the program, which manages its own onward connection. Words and numbers that are still readable from the operator's messages, entries or file names are highlighted. **Send this** releases the request on screen and only that one; **Edit** returns to the message without sending. This step cannot be switched off for an outside provider.

The coding of names reduces what has to be checked, but it can miss a name, for example a surname that is an ordinary word. The preview and the operator's confirmation are the safeguard. Keep personal details out of sample names and out of the conversation.

### 15.7 Reading design documents

The Assistant can prepare the plate map and the panel from a plate design or a kit certificate.

1. Choose **Attach files** in the Assistant, or drop the files on the panel. PDF, PowerPoint (`.pptx`), Word (`.docx`), Excel (`.xlsx`), CSV, and photographs in PNG or JPEG format are accepted, up to eight files of at most 12 MiB each.
2. Select a file name to inspect what was read on this computer: the text, the tables and the pictures. Tick the files to use.
3. Type any correction into the message field, for example "Use plate Green. A4 diluted 1:12.", and choose **Propose set-up**.
4. Review the entries in the bar. Each document reading cites the file and page, slide or sheet. A typed correction takes precedence over a conflicting reading. Then choose **Accept all**, **Change** or **Dismiss all**.

![The Assistant after reading a sample list, with two entries that cite the first sheet of the file](img/12-design.png)

*Figure 21. Entries prepared from an attached sample list. Each entry cites the file and its sheet. Wells E7 and E8 are marked on the map with the proposed dilution and name. The table was read on this computer without a model, as the note below the entries states.*

Excel and CSV tables are read on this computer and need no model. PDF, PowerPoint, Word and photographs need a model; scans and photographs need a model that reads images.

**Preparing a table.** Use one table per sheet. A list can begin with `Well,Sample,Matrix,Dilution`. A dilution supplied for a well alone need not replace its name. Quote a decimal comma in a comma-separated file, for example `"1,5"`. Use both labelled axes on a grid. They can be exchanged or incomplete. Leave cells empty for wells that are to remain unchanged. To distinguish a sample named like a standard from a standard level, give it a row with explicit Well, Type and Name fields. Define abbreviations in the legend and give the position of each level for an unusual series.

**Preparing a certificate.** Keep the bead code, analyte and top concentration in the same row or column. Repeat headings on continuation pages and name the analyte beside each concentration in a separate list. The reader recognises forms such as IL-1β and IL-1beta. Give the unit in the record, heading or caption, and distinguish catalogue numbers, lot numbers and volumes. For a slide, align each text box under its heading. For a PDF, check the borders between columns and any text crossing a border. The reader uses character positions and, in the absence of rules, spacing. Word page numbers follow saved breaks and can differ from the printed copy. Use PDF when page numbering matters.

**Selecting the plate.** Name the intended plate in the message if the document describes several. Give the session name and operator on separate labelled lines. Inspect the cited page and the fields left open. A conflicting correction printed elsewhere in the document is another reading. Type the intended value with its well or analyte to resolve the conflict.

**What "Not filled" means.** Under **Not filled**, the Assistant lists recognised gaps and conflicts with their reasons. Other fields can be missing without a question. In the absence of an explicit correction, a field can be left open when two readings of the document disagree, when a label is unclear, when a cell is merged or damaged, or when a value was seen only in a picture. **Accept all** leaves these fields unchanged. Select a question to open its form, check the source, and enter the value by hand. A document can never confirm a kit lot or leave a standard out; both remain decisions of the operator.

For an outside provider, inspect **Design pages** and every picture in the preview before **Send this**. Names inside pictures, including the picture of a PDF page, remain visible.

## 16. Good practice and a checklist before reporting results

**At the bench and at the cytometer.**

- Run the standards in duplicate and include the blank.
- Acquire enough events. A few hundred beads per analyte and well leave a margin above the minimum of 30.
- Export one FCS file per well, and name the files by well position.
- Record the lot number of the kit, and keep the certificate of analysis with the data.
- Write down the dilution of every sample before it goes on the plate.

**In the program.**

- Take the top concentrations from the certificate of the lot, never from memory or from another lot.
- Scan the contact sheet of the gates once, even when nothing is flagged.
- Decide every item that needs a decision before reporting, and add a note when keeping something as it is.
- Leave a standard out only for a reason that can be stated, and state it.
- Compare groups at the same dilution. Do not average the dilutions of a sample that disagree.
- Treat a value with a dagger as an indication and a bound as a bound. Do not replace `< x` by zero or by x in a statistic without saying so.
- Export the session file with the results, and archive it with the raw files.

**Checklist before results leave the laboratory.**

| Check | Where |
|---|---|
| The panel names the right analyte on every bead code, checked against the manual of the kit | Plate, Panel tab |
| The top concentrations and the unit match the certificate of the lot, and the confirmation box is ticked | Plate, Panel tab |
| The plate map, the sample names and the dilution of every sample are right | Plate, Wells tab |
| Every oval sits on its cluster, and every classification peak lies in its band | Gates, contact sheet in both views |
| No well has a split population or too few beads without a recorded decision | Signals, To review |
| Every curve reads "Good fit", or the reason for "Check this curve" is understood | Curves |
| Every standard well that was left out has a reason | Curves; decision log |
| No item that needs a decision is open, or the open items are stated in the report | To review; Export dialogue |
| Samples above the ULOQ have a quantifiable result at a higher dilution, or a repeat is planned | Results |
| The dilutions of each sample agree, or the disagreement is explained | Results, Plots |
| No result is withheld without having been looked at on Gates | Results |
| The report, the workbook and the session file are exported and stored with the raw files | Export |

## 17. Troubleshooting

| Symptom | Cause | Remedy |
|---|---|---|
| The operating system refuses to open the application, or warns that the publisher is unknown. | The packaged builds carry no verified publisher. | Follow section 3.3 for a copy that came from the laboratory. If the institution blocks the application, contact the information technology staff. |
| The first start from source takes several minutes, or stops with a message about Python. | The first start installs the required packages and can require internet access again if the environment or requirements change. Python 3.10 or later was not found. | Wait for the installation to finish. Install Python from python.org (on Windows with "Add python.exe to PATH") and start again. |
| The page shows "This page needs a new address". | Every address works once. The page was reloaded in a new browser, or the program was started again. | Source edition: press Enter in the terminal and open the new address. Packaged application: choose **Open in browser** in the control window. |
| A message reads "The server did not answer." | The program was stopped, or its terminal or control window was closed. | Start the program again and open the session from **Recent sessions**. Check that the last edit was saved. |
| A folder does not open: "The folder … does not exist or cannot be read", or "This folder could not be found. Check its name and location." | The path is mistyped; the path was pasted with quotation marks around it; a network drive is not connected; under Windows Subsystem for Linux, a Windows path such as `C:\…` was typed. | Remove quotation marks. Use **Browse folders** to walk to the folder. Under Windows Subsystem for Linux, use the Linux form of the path, using the mount point for the appropriate drive. Copy the files to a local folder if the drive is unreliable. |
| A folder opens with no files: "The folder … holds no FCS files", or "No FCS files in this folder". | The FCS files lie in a subfolder, or the export from the cytometer wrote another format. | Choose the folder that directly holds the files of one plate. Export FCS 2.0, 3.0 or 3.1 files from the cytometer. |
| Files are refused as FCS 3.2. | The program does not read FCS 3.2. | Export the files in FCS 3.1 or 3.0 from the acquisition software. |
| “2 files of this folder could not be used.” | A file was cut short while copying, or is of another kind. | Copy the file again from the cytometer. The other wells are analysed without it. |
| A session file is refused because its format is incompatible. | The program reads only `legendplex-analyzer-session/3` and does not convert other formats. | Open the raw folder as a new analysis. Import the exported layout and panel if available, and repeat the decisions from the saved report. |
| A session is not opened because raw files are missing or differ. | A raw file was moved, renamed, replaced or changed after the analysis. | Restore the originals to their recorded location or supply their folder through the server interface. If the files were replaced deliberately, open them as a new session. |
| An item questions the method used to place the saved gates. | The method identifier on an automatic oval or band is missing or differs from the one in use. Results are computed with the stored gates. | Choose in the item whether to place the gates again with the current method or to keep the stored gates. |
| The wells are in the wrong places on the map. | The files may have been placed in acquisition order or a standard level may have been read as a well. | Check the assignments against the labels. If necessary, correct the well names on copies and open them as a new plate. A layout alone does not reassign files. |
| No panel can be chosen from the library for a kit. | The kit is not in the library, or it is a custom mix. | Use **Build a mix** or **One analyte**, and take the bead codes from the manual of the kit. |
| An analyte has signals but no concentrations, and its curve reads "The top concentration of this analyte is not known yet." | The top standard concentration is missing. | Enter it from the certificate on the Panel tab. |
| No curve appears for an analyte. | Fewer than four distinct positive standard levels or five standard wells are usable, or the fit failed. | Check that the standard wells are assigned and gated, and that they hold enough beads. The Curves step states what is missing. |
| The form refuses a dilution of 0.1, or an imported dilution needs confirmation. | The form expects a factor of at least 1. Layout import reads 0.1 as 1:10 and raises a review item. | For a tenfold dilution enter 10. Check the saved reading below the field or the layout review item. |
| Many results read `> x`. | The samples are too concentrated for the dilution used. | Use the results of the higher dilution, or repeat at a higher dilution. With valid limits the program can suggest a dilution when all usable readings are high. |
| A result reads "withheld". | The bead identity is uncertain in that well (section 8.4). | Open the well on Gates, inspect the peaks, preview **Fit ovals and bands**, and fit or keep. If the signal changed during the acquisition, the result can stay withheld. |
| A result reads "not reportable". | Too few beads, no signal, no usable curve or a capture problem after a gate change. | Check the count on Signals, the gates and the curve. Acquire the well again if possible. |
| A mean reads "1 of 2 wells". | One replicate well did not contribute. | Choose the cell and read the chain of evidence of both wells. |
| All standards are weak and the curves are flat. | The standard was wrongly dissolved or diluted, or a reagent was missing. | Nothing in the software repairs this. Repeat the assay. |
| The Assistant asks for the address of a model server: "Enter the address of the model server, for example http://localhost:8000/v1, then save." | The address field is empty. | Enter the address of the server, including the port. The program adds `http://` and `/v1` when they are missing. Check with the person who runs the server that it is reachable from this computer. |
| The badge reads "leaves this computer" for a server that is believed to be local. | The name of the server resolves to a public address, or cannot be resolved. | Use the address of the server inside the private network. The program judges the location from the address and cannot be told that an outside address is inside. |
| The access key of a model server is asked for again. | A key belongs to one address. The address was changed. | Enter the key for the new address. |
| The model check says "use for explanations only". | The model met the minimum criteria for explanations but missed at least one screening criterion in section 15.2. | Use the model to explain and to prepare entries, not to screen gates. Try the thinking level **High** for the checks, or a model that reads images better, and check again. |
| The model check says "not reliable", or a review of gates returns nothing useful. | The model cannot read the plots, or its answers do not follow the required form. | Choose a model that reads images. The OpenRouter list includes only models advertised as accepting pictures. |
| A request to an outside provider is not sent, with "The request changed or its approval expired. Review it again." | The request changed or the approval expired. | Review the new preview and choose **Send this** again. |
| An answer of the Assistant is not shown: "The answer did not follow the required form, even after one repair". | The model returned an answer that the program could not check. | Ask again, or choose another model. Nothing was changed. |
| After **Accept all**, some fields of a design document are still empty. | **Not filled** can identify conflicting readings or picture-only values. An omission can also go undetected. | Select each question, check the source, and enter the value by hand. |

## 18. Glossary

| Term | Meaning |
|---|---|
| 4PL, 5PL | Four-parameter and five-parameter logistic curves. The four parameters are the lower plateau, the upper plateau, the midpoint and the slope; the fifth allows the curve to be asymmetric. |
| Adjusted for dilution | The concentration in the well multiplied by the dilution factor: the concentration in the original sample. |
| Analyte | A substance that the assay measures, for example the cytokine IL-6. |
| Band (identity band) | The interval of the classification signal that selects the beads of one identity. |
| Bead code | The name of a bead identity, for example A4 or B6. The letter is the size class, the number the level of the classification dye. |
| Blank | A well without analyte; standard level C0. |
| Bound | A result given as `< x` or `> x` because it lies beyond a limit. |
| Calibration set | A group of standards and the samples read from their curves, for plates with more than one standard series. |
| Certificate of analysis | The document of a kit lot that states the top standard concentration of each analyte. |
| Chain of evidence | The strip that follows one value from its beads to its concentration. |
| Classification | The channel that reads the internal dye by which bead identities differ, usually APC. |
| Contact sheet | The view of all 96 scatter plots on one page. |
| CV | Coefficient of variation: a spread relative to its centre, in percent. The robust CV is computed from the median and the median absolute deviation. |
| Decision log | The record of every change to an analysis, with time, author, source and reason. |
| Dilution factor | The factor by which a sample was diluted before it was pipetted into the well; 20 for a dilution of 1:20. |
| Event | One measurement recorded by the cytometer, which can include an aggregate. |
| FCS | Flow Cytometry Standard, the file format of flow cytometers. |
| Gate | A region that selects events. The program uses ovals on scatter and bands on the classification signal. |
| In the well | The concentration that the curve gives for the liquid that was pipetted into the well. |
| Kit lot | One production batch of a kit. Top concentrations differ between lots. |
| Level | A step of the standard series, C0 (blank) to C7 (top standard) in an eight-level series. |
| LOD | Limit of detection: the lowest concentration that can be told from the blank. |
| LLOQ, ULOQ | Lower and upper limit of quantification: the ends of the quantifiable range. |
| Main population | The beads of a band whose reporter value lies within log10(3.2) of the transformed median of the band on the scale described in Methods and Validation. |
| Oval (size gate) | The ellipse on forward against side scatter that selects one bead size. |
| Panel | The list of bead codes, analytes and top standard concentrations of one kit. |
| Plate map | The description of what each well contains. |
| Quantifiable range | The range of concentrations, from LLOQ to ULOQ, within which a number is reported without a mark. |
| Recovery | The back-calculated concentration of a standard or control divided by its known concentration, in percent. |
| Replicates | Wells that agree in type, name, group, matrix, dilution, level and calibration set. Unnamed samples and controls remain separate. |
| Reporter | The channel that reads the amount of analyte bound to a bead, usually PE. |
| Review item | An entry of the list To review: something that needs a decision or is worth a look, or an informational note. |
| Sample matrix | The kind of fluid of a sample, for example serum, plasma or cell-culture supernatant. |
| Session | One plate under analysis, with its settings and decisions. |
| Signal | The one number that summarises the reporter values of one bead identity in one well. |
| Size class | A (small beads) or B (large beads). |
| Standard | A well with a known concentration of every analyte, used to fit the curves. |
| Tightness | The setting that determines how closely the ovals outline the dense core of a cluster. |
| Top standard | The highest standard level; its concentration for each analyte stands on the certificate of the lot. |
| Withheld | The status of a result whose bead identity is uncertain; the concentration is left blank. |

## 19. Keyboard shortcuts

Press **?** on any step to see this list in the program. The page shortcuts do not apply while editing text or using an input or selection field.

| Key | Action |
|---|---|
| ← → ↑ ↓ | Move to the neighbouring well unless a slider or oval has focus |
| [ and ] | Previous or next analyte |
| 1 2 3 4 5 | Plate, Gates, Signals, Curves, Results |
| Space | In Well mode on Gates, mark the well as inspected and advance, unless a link has focus |
| Enter | On the contact sheet, open the selected well when no control has focus |
| Escape | Clear a highlight, close a dialogue, or return from a well to the plate or from a detailed curve to all analytes |
| Ctrl+z | Undo the last change (also z alone; Cmd+z on a Mac) |
| Ctrl+Shift+z | Redo (also Ctrl+y, or Shift+z alone) |
| Shift-click | Add a well to the chosen wells, in the plate navigator, the contact sheet and the plate map |
| ? | Show the list of shortcuts |
