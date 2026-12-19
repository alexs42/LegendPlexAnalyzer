# LegendPlex Analyzer

## From beads to concentrations

Review cut for a research audience. All plates are simulated. Read the quoted lines only. The short chapter cards are silent. The spoken master is `narration.json`.

## 00:00.00  Cold open

**00:00.00  ·  O1**  F7 as found · The same well on the plate · Push into the two missed clusters

> Can you trust a concentration when the gate misses the beads?

**00:05.30  ·  O2**  Dashed refit · Fit accepted on F7 · Reporter distributions in Night · Read the curve · Dilution correction · Refit proposal beside the plot

> Follow the signal through LegendPlex Analyzer, and see how you can put the Assistant to work.

## 00:12.70  The assay

**00:15.10  ·  A1**  Mixed capture beads drift into two rows.

> Imagine holding a whole panel of protein measurements in a single well. How do you tell them apart?

**00:22.40  ·  A2**  Two size classes and a gradient of internal dye.

> Start with size. Here you have small beads and large beads, each with different levels of red classification dye.

**00:30.10  ·  A3**  Isolate a single identity. The kit maps the code to the analyte.

> Together, size and brightness give you a bead code. Your kit tells you which analyte goes with that code.

**00:37.80  ·  A4**  A magnified bead surface with capture antibodies and binding analyte.

> Look closer. Each bead population carries a capture antibody for its own target. Watch the analyte bind.

**00:44.73  ·  A5**  Detection antibodies land on occupied sites. Identify the biotin tag.

> A biotinylated detection antibody binds a second site on the captured analyte. Now you have a sandwich.

**00:51.67  ·  A6**  Streptavidin–PE attaches to the tags. Compare reporter brightness.

> Streptavidin coupled to phycoerythrin binds the biotin. The more analyte you capture, the brighter the reporter signal.

**00:58.60  ·  A7**  Bead transit across the beam. Scatter separates A and B.

> As each bead passes through the cytometer, you use forward and side scatter to separate the size classes.

**01:05.90  ·  A8**  Classification peaks and reporter readings build alongside scatter.

> Within each size, the classification dye gives you identity. The reporter tells you how much analyte that bead bound.

## 01:13.60  The statistics

**01:16.00  ·  B1**  A cloud from a single classification band becomes a dot histogram.

> Take the beads of one identity in one well. Line them up by reporter brightness, and a distribution takes shape.

**01:24.10  ·  B2**  Trace the median through the ordered reporter readings.

> For a compact population like this, you normally use the median of the main group. Half the readings sit on either side.

**01:33.00  ·  B3**  Known concentrations along the horizontal log axis. Paired standard wells rise into place.

> To turn that signal into a concentration, you need standards from this plate. Each standard well contributes its own point.

**01:41.10  ·  B4**  Draw the four-parameter logistic fit with linear signal axis.

> Fit a four parameter logistic curve. On a logarithmic concentration axis, you can see its symmetric rise between the plateaus.

**01:49.20  ·  B5**  Overlay the five-parameter logistic alternative.

> A five parameter curve can bend asymmetrically. With enough levels, an eff test helps the program choose between the fits.

**01:57.30  ·  B6**  Inverse prediction from sample signal to in-well concentration.

> Now bring back your sample. Trace its signal across to the fitted curve, then drop straight down to read the concentration.

**02:05.80  ·  B7**  Estimated detection threshold near the blank.

> How low can you go? The estimated limit of detection tells you when a signal can be distinguished from blank noise.

**02:14.30  ·  B8**  The quantifiable interval aligns with passing standard levels.

> Quantification asks more. Standard recovery and predicted precision help set the lower and upper limits of the range you see in teal.

**02:23.20  ·  B9**  Animate the dilution correction on an illustrative sample.

> Finally, multiply the concentration in the well by your dilution factor. That gives you the estimate for the original sample.

## 02:31.30  Opening a plate

**02:33.70  ·  S1**  Application name on the start page · Follow the five illustrated steps

> You can run LegendPlex Analyzer in your browser, on your computer. Everything you see here uses simulated plates.

**02:41.00  ·  S2**  Drop area for a folder of FCS files · Type the simulated single-plate folder path and open its files

> Put the files for one plate in a folder, with one file per well. You can drop them here, or enter the path.

**02:50.27  ·  S3**  The guidance line reports one classification peak

> Open the files. Here the program finds a single classification peak. That fits a kit for one analyte.

## 02:57.57  Plate

**02:59.97  ·  P1**  Unassigned wells · Import a layout file · Enable the Assistant

> Your map is still empty. You could import a layout, or you can switch on the optional Assistant.

**03:07.27  ·  P2**  Local model badge · Read the disclosure below the chat box

> Check the badge. This model runs locally. On Plate, you send text, including sample labels. Keep personal details out of chat.

**03:16.53  ·  P3**  Type the single-analyte kit description · Local reply, operator-supplied analyte, missing bead code and lot value

> Tell it what kit you used. Watch what happens when you type that you only measured interleukin six.

**03:23.83  ·  P4**  Check the missing top and bead code · See the source tag next to the missing code

> The files can’t tell you a bead code from a lone peak. You need that assignment from your kit.

**03:31.53  ·  P5**  Enter a top standard in ng/mL and request pg/mL

> Give the top standard in nanograms per milliliter. Ask for picograms per milliliter in the panel.

**03:38.07  ·  P6**  Conversion in the reply beside the pending panel · Conversion in the draft and a warning about the code

> Look at the conversion. Ten nanograms per milliliter becomes ten thousand picograms per milliliter. The draft still lacks a code.

**03:45.77  ·  P7**  Specify the bead assignment and duplicate standard columns · Inspect the waiting map from blank through top standard

> Make the link explicit. Interleukin six is on bead bee four. Describe your duplicate standards and put the blank in row A.

**03:54.67  ·  P8**  Check the blue panel fields · Values tagged “you said” · Sample types tagged “from the files”

> Check the blue fields against your lot certificate. The tags tell you which values came from you and which came from the files.

**04:03.93  ·  P9**  Check matrix and dilution questions · Inspect the proposed replacements

> See “Please check”? The matrix and sample dilutions still need your attention. You can inspect each replacement before you commit.

**04:12.03  ·  P10**  Accept all three entries · Applied entries and warning about unassigned dilution factors

> Try Accept all. That saves the panel, standard layout and sample assignments together. Notice the warning about missing dilution factors.

**04:20.13  ·  P11**  Choose Undo in the change bar · One Undo restores unassigned wells and blank panel fields

> One Undo takes the whole set back. Watch the analyte and top standard clear.

**04:25.87  ·  P12**  Recent sessions · Open the demonstration plate · The completed map

> Here’s where you can resume a saved session. Now open the demonstration plate for a complete map.

**04:32.80  ·  P13**  Pick sample A3 next to the standard columns · Group and dilution · Dilution calculator

> Find your standards in blue. Pick a sample to see its group and dilution, or calculate a dilution from volumes.

**04:40.90  ·  P14**  Open Channels · Detector assignments and reasons for each choice

> Under Channels, check which detector reads the classification dye and which reads the reporter. Each choice comes with an explanation.

**04:49.00  ·  P15**  Detected peaks, panel library and custom mix · Bead identities, analytes and top standard concentrations

> In Panel, compare the peaks with the library, or build a mix. Match every bead to its analyte and lot specific top standard.

## 04:58.27  Gates

**05:00.67  ·  G1**  Plate view with common axes · Select Classification · Compare peak positions

> On Gates, scan the wells on shared axes. Switch from scatter to classification to compare the peaks across your plate.

**05:08.77  ·  G2**  Select A3 on scatter · Check both gates against the cores · Read the classification bands

> Back on scatter, open well ay three. Both dark cores sit inside their ovals. Each red band picks out one identity.

**05:17.27  ·  G3**  Request a visual gate review of A3 · Review of A3 with no change recommended

> Ask the Assistant to check these gates. It sees the dense cores inside the ovals and recommends no change.

**05:24.97  ·  G4**  Select F7 on the well navigator · Compare displaced clusters to their gates · Ask for a review of F7

> Now check well eff seven. Can you spot the difference? Both clusters sit above and to the right of their gates.

**05:33.47  ·  G5**  The Assistant identifies the displacement in F7 · Open What was sent under the F7 review

> The Assistant spots the displacement too. Open What was sent to see the evidence behind this review.

**05:40.40  ·  G6**  The scatter image attached to the F7 request · The classification and reporter images in that request · Task and plot instructions sent for F7

> You send the scatter plot, classification and reporter plots, instructions and measurements. Your raw files stay out of the request.

**05:48.50  ·  G7**  The proposed refit and Preview control · Dashed F7 refit preview over the original ovals

> Here’s its proposal. Preview the refit. Look for the dashed outlines around the clusters. Your current gates are still in place.

**05:57.00  ·  G8**  Choose Apply · Check the new ovals · The bar summarizing affected results in other wells

> Choose Apply. The program fits the gates to this well, rechecks identities, and shows you which other results changed.

## 06:04.70  Signals

**06:07.10  ·  D1**  G4 on the Gates page · Request a gate review · Reporter rows in the actual G4 review image

> Try the same visual check on gee four. Look at the reporter plots. You can see paired clouds along each row.

**06:15.60  ·  D2**  The initial review misses the split visible in G4

> This time the model misses the split. It says each row has just one cloud.

**06:21.73  ·  D3**  Ask how many clouds appear per row on the Gates plots · The focused answer identifies the paired clouds on G4

> Ask specifically how many clouds it sees per row. Now it reports two. Check that against the measurements.

**06:29.03  ·  D3a**  Compare band B9 to the measurements sent for G4

> Here are the well measurements that accompany those pictures.

**06:32.80  ·  D4**  Two peaks in the G4 reporter distribution · Main, lower, upper and all-bead choices, and heat map controls

> On Signals, the reporter trace has two peaks. You can keep the main population, choose a group, or include all beads.

**06:41.30  ·  D5**  Main, lower, upper and all-bead choices, and heat map controls · Low count at B10 in the bead count heat map · B10 signal, contributing bead count and unreportable concentration

> Switch the heat map to bead counts. In bee ten, the signal is visible, but too few beads contributed for a concentration.

## 06:50.20  Curves

**06:52.60  ·  C1**  Overview of the fits · Choose the IL-5 curve · Check its narrow quantifiable range

> Open Curves. Each analyte has its own calibration. Look at that narrow teal strip for interleukin five.

**06:59.53  ·  C2**  Ask why the IL-5 upper limit is low · The Assistant links the shortened range to D2

> Ask why the upper limit of quantification is so low. The Assistant points to standard well dee two.

**07:06.83  ·  C3**  D2 high above the fitted curve · Preview the change suggested for the IL-5 curve · Read the solid and dashed fits with and without D2

> That point sits well above the curve. Its recovery breaks the run of passing standards. Preview the fit without it.

**07:14.93  ·  C4**  Inspect D2 on the selected curve · Check standard recovery and available reasons · Choose the reason and scope of the exclusion

> The dashed line shows the alternative. You decide whether to exclude the well. Record your reason and choose which curves it affects.

**07:23.83  ·  C5**  Preview the effects on other wells · Confirm exclusion on every curve · Expanded range after excluding the simulated faulty standard

> Here the simulated error affects every analyte. Review the changes, confirm, and watch the range expand.

## 07:30.37  Results and export

**07:32.77  ·  R1**  Results toolbar with replicate means selected · Read the selected row on the in-well basis · Read the adjusted row and locate individual wells

> On Results, compare the concentration in the well with the value adjusted for dilution. Watch the same row change.

**07:40.47  ·  R2**  Select Wells · A lower bound for IL-6 · Pick the dagger-marked IL-2 estimate

> Switch from replicate means to individual wells. A greater than sign gives you a bound. What about that dagger?

**07:48.17  ·  R3**  Ask about the dagger with a marked cell selected · Read the explanation alongside the selected value

> Ask the Assistant. The analyte was detected, but the estimate falls below the lower limit of quantification.

**07:55.10  ·  R4**  Open IL-10 in Plots · Compare the groups · Check agreement across dilutions

> Open Plots and pick interleukin ten. You can compare groups and check whether different dilutions agree after adjustment.

**08:02.40  ·  R5**  Ask for the stimulated and unstimulated group comparison · Assistant comparison by group and dilution, including bounds

> Ask it to compare the stimulated and unstimulated groups. Read each dilution separately. Which samples actually contribute to the medians?

**08:10.50  ·  R6**  Read the medians at the same dilution · Locate the low unstimulated readings

> Only quantifiable samples count here. The stimulated group reads higher. Notice how many unstimulated results fall below the quantifiable range.

**08:18.60  ·  R7**  A3 classification shift on the separate dye-shift plate · Classification peaks displaced relative to the B8 and B9 bands · Withheld result cells and the identity warning

> On a separate test plate, a shift in classification makes bead identity uncertain. The program withholds those concentrations and tells you why.

**08:27.50  ·  R8**  Return to the demonstration session and choose Export · Results workbook download and tidy table · Figure types and export formats · Open items printed in the downloaded report

> Back on the demonstration plate, choose Export. Download the workbook, tables or figures. The report keeps open issues visible.

**08:35.20  ·  R9**  Decision log in the downloaded report · The accepted gate adjustment for F7 · D2 exclusion and the operator’s reason

> Read the decision log. You can see the gate change you accepted and the reason you left out a standard.

## 08:43.30  Closing

**08:43.30  ·  E1**  Read the corrected concentration · Trace the curve to the reporter peak · Return to gated beads in the selected well

> Pick a result and follow it back. There’s your curve, your signal, and the beads behind the number.

**08:50.60  ·  E2**  For research use

> Try it yourself with the demonstration plate in LegendPlex Analyzer.
