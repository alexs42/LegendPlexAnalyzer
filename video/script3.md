# LegendPlex Analyzer · Voice script

[Chapters](voice/chapters.json) · [Picture](out/third_cut_silent.mp4) · [SRT](out/third_cut_silent.srt) · [WebVTT](out/third_cut_silent.vtt)

Times mark picture cues. The eight chapter cards are silent.

## Cold open

| In | ID | Display | Spoken |
|---|---|---|---|
| 00:00.00 | O1 | Can you trust a concentration when the gate misses the beads? | Can you trust a concentration when the gate misses the beads? |
| 00:03.90 | O2 | Follow the signal through LegendPlex Analyzer, and see how you can put the Assistant to work. | Follow the signal through LegendPlex Analyzer, and see how you can put the Assistant to work. |

## The assay

| In | ID | Display | Spoken |
|---|---|---|---|
| 00:11.90 | A1 | Imagine holding a whole panel of protein measurements in a single well. How do you tell them apart? | Imagine holding a whole panel of protein measurements in a single well. How do you tell them apart? |
| 00:18.80 | A2 | Start with size. Here you have small beads and large beads, each with different levels of red classification dye. | Start with size. Here you have small beads and large beads, each with different levels of red classification dye. |
| 00:26.10 | A3 | Together, size and brightness give you a bead code. Your kit tells you which analyte goes with that code. | Together, size and brightness give you a bead code. Your kit tells you which analyte goes with that code. |
| 00:33.60 | A4 | Look closer. Each bead population carries a capture antibody for its own target. Watch the analyte bind. | Look closer. Each bead population carries a capture antibody for its own target. Watch the analyte bind. |
| 00:40.20 | A5 | A biotinylated detection antibody binds a second site on the captured analyte. Now you have a sandwich. | A biotinylated detection antibody binds a second site on the captured analyte. Now you have a sandwich. |
| 00:47.47 | A6 | Streptavidin coupled to phycoerythrin binds the biotin. The more analyte you capture, the brighter the reporter signal. | Streptavidin coupled to phycoerythrin binds the biotin. The more analyte you capture, the brighter the reporter signal. |
| 00:55.87 | A7 | As each bead passes through the cytometer, you use forward and side scatter to separate the size classes. | As each bead passes through the cytometer, you use forward and side scatter to separate the size classes. |
| 01:02.77 | A8 | Within each size, the classification dye gives you identity. The reporter tells you how much analyte that bead bound. | Within each size, the classification dye gives you identity. The reporter tells you how much analyte that bead bound. |

## The statistics

| In | ID | Display | Spoken |
|---|---|---|---|
| 01:12.17 | B1 | Take the beads of one identity in one well. Line them up by reporter brightness, and a distribution takes shape. | Take the beads of one identity in one well. Line them up by reporter brightness, and a distribution takes shape. |
| 01:19.77 | B2 | For a compact population like this, you normally use the median of the main group. Half the readings sit on either side. | For a compact population like this, you normally use the median of the main group. Half the readings sit on either side. |
| 01:27.90 | B3 | To turn that signal into a concentration, you need standards from this plate. Each standard well contributes its own point. | To turn that signal into a concentration, you need standards from this plate. Each standard well contributes its own point. |
| 01:35.60 | B4 | Fit a four-parameter logistic curve. On a logarithmic concentration axis, you can see its symmetric rise between the plateaus. | Fit a four parameter logistic curve. On a logarithmic concentration axis, you can see its symmetric rise between the plateaus. |
| 01:43.60 | B5 | A five-parameter curve can bend asymmetrically. With enough levels, an F-test helps the program choose between the fits. | A five parameter curve can bend asymmetrically. With enough levels, an F test helps the program choose between the fits. |
| 01:51.50 | B6 | Now bring back your sample. Trace its signal across to the fitted curve, then drop straight down to read the concentration. | Now bring back your sample. Trace its signal across to the fitted curve, then drop straight down to read the concentration. |
| 01:59.50 | B7 | How low can you go? The estimated limit of detection tells you when a signal can be distinguished from blank noise. | How low can you go? The estimated limit of detection tells you when a signal can be distinguished from blank noise. |
| 02:07.10 | B8 | Quantification asks more. Standard recovery and predicted precision help set the lower and upper limits of the range you see in teal. | Quantification asks more. Standard recovery and predicted precision help set the lower and upper limits of the range you see in teal. |
| 02:15.50 | B9 | Finally, multiply the concentration in the well by your dilution factor. That gives you the estimate for the original sample. | Finally, multiply the concentration in the well by your dilution factor. That gives you the estimate for the original sample. |

## Opening a plate

| In | ID | Display | Spoken |
|---|---|---|---|
| 02:25.00 | S1 | You can run LegendPlex Analyzer in your browser, on your computer. Everything you see here uses simulated plates. | You can run LegendPlex Analyzer in your browser, on your computer. Everything you see here uses simulated plates. |
| 02:32.30 | S2 | Put the files for one plate in a folder, with one file per well. You can drop them here, or enter the path. | Put the files for one plate in a folder, with one file per well. You can drop them here, or enter the path. |
| 02:42.00 | S3 | Open the files. Here the program finds a single classification peak. That fits a kit for one analyte. | Open the files. Here the program finds a single classification peak. That fits a kit for one analyte. |

## Plate

| In | ID | Display | Spoken |
|---|---|---|---|
| 02:50.50 | P1 | Your map is still empty. You could import a layout, or you can switch on the optional Assistant. | Your map is still empty. You could import a layout, or you can switch on the optional Assistant. |
| 02:57.60 | P2 | Check the badge. This model runs locally. On Plate, you send text, including sample labels. Keep personal details out of chat. | Check the badge. This model runs locally. On Plate, you send text, including sample labels. Keep personal details out of chat. |
| 03:06.50 | P3 | Tell it what kit you used. Watch what happens when you type that you only measured IL-6. | Tell it what kit you used. Watch what happens when you type that you only measured interleukin six. |
| 03:14.00 | P4 | The files can’t tell you a bead code from a lone peak. You need that assignment from your kit. | The files can’t tell you a bead code from a lone peak. You need that assignment from your kit. |
| 03:21.93 | P5 | Give just the top standard, 10 ng/mL. Ask for pg/mL. | Give just the top standard, ten nanograms per milliliter. Ask for picograms per milliliter. |
| 03:28.53 | P6 | Check the conversion in the draft. 10,000 pg/mL. The bead code is still missing. | Check the conversion in the draft. Ten thousand picograms per milliliter. The bead code is still missing. |
| 03:37.03 | P7 | Now give the code. IL-6 is on bead B4. Put duplicate standards in columns 1 and 2, with blanks in row A. | Now give the code. Interleukin six is on bead B four. Put duplicate standards in columns one and two, with blanks in row A. |
| 03:48.23 | P8 | Check the blue fields against your lot certificate. Earlier values appear beside the messages that supplied them. | Check the blue fields against your lot certificate. Earlier values appear beside the messages that supplied them. |
| 03:56.63 | P9 | The Assistant asks about the sample matrix. Accept all applies only the values read from your last message. | The Assistant asks about the sample matrix. Accept all applies only the values read from your last message. |
| 04:05.33 | P10 | Values from before your last message are kept only when you say so. Choose Keep for the top standard, then Keep all for the rest. | Values from before your last message are kept only when you say so. Choose Keep for the top standard, then Keep all for the rest. |
| 04:17.33 | P11 | Choose Accept all again to save the completed panel. Undo reverses just that batch. The standards stay in place. | Choose Accept all again to save the completed panel. Undo reverses just that batch. The standards stay in place. |
| 04:27.03 | P12 | Here’s where you can resume a saved session. Now open the demonstration plate for a complete map. | Here’s where you can resume a saved session. Now open the demonstration plate for a complete map. |
| 04:34.23 | P13 | Find your standards in blue. Pick a sample to see its group and dilution, or calculate a dilution from volumes. | Find your standards in blue. Pick a sample to see its group and dilution, or calculate a dilution from volumes. |
| 04:42.60 | P14 | Under Channels, check which detector reads the classification dye and which reads the reporter. Each choice comes with an explanation. | Under Channels, check which detector reads the classification dye and which reads the reporter. Each choice comes with an explanation. |
| 04:50.40 | P15 | In Panel, compare the peaks with the library, or build a mix. Match every bead to its analyte and lot-specific top standard. | In Panel, compare the peaks with the library, or build a mix. Match every bead to its analyte and lot specific top standard. |

## Gates

| In | ID | Display | Spoken |
|---|---|---|---|
| 05:01.50 | G1 | On Gates, scan the wells on shared axes. Switch from scatter to classification to compare the peaks across your plate. | On Gates, scan the wells on shared axes. Switch from scatter to classification to compare the peaks across your plate. |
| 05:09.70 | G2 | Back on scatter, open well A3. Both dark cores sit inside their ovals. Each red band picks out one identity. | Back on scatter, open well A three. Both dark cores sit inside their ovals. Each red band picks out one identity. |
| 05:18.90 | G3 | Ask the Assistant to check these gates. It sees the dense cores inside the ovals and recommends no change. | Ask the Assistant to check these gates. It sees the dense cores inside the ovals and recommends no change. |
| 05:28.30 | G4 | Now check well F7. Can you spot the difference? Both clusters sit above and to the right of their gates. | Now check well F seven. Can you spot the difference? Both clusters sit above and to the right of their gates. |
| 05:37.30 | G5 | The Assistant spots the displacement too. Open What was sent to see the evidence behind this review. | The Assistant spots the displacement too. Open What was sent to see the evidence behind this review. |
| 05:46.73 | G6 | You send the scatter plot, classification and reporter plots, instructions and measurements. Your raw files stay out of the request. | You send the scatter plot, classification and reporter plots, instructions and measurements. Your raw files stay out of the request. |
| 05:56.83 | G7 | Here’s its proposal. Preview the refit. Look for the dashed outlines around the clusters. Your current gates are still in place. | Here’s its proposal. Preview the refit. Look for the dashed outlines around the clusters. Your current gates are still in place. |
| 06:05.33 | G8 | Choose Apply. The program fits the gates to this well, rechecks identities, and shows you which other results changed. | Choose Apply. The program fits the gates to this well, rechecks identities, and shows you which other results changed. |

## Signals

| In | ID | Display | Spoken |
|---|---|---|---|
| 06:15.83 | D1 | Try the same visual check on G4. Look at the reporter plots. You can see paired clouds along each row. | Try the same visual check on G four. Look at the reporter plots. You can see paired clouds along each row. |
| 06:23.87 | D2 | This time the model misses the split. It says each row has just one cloud. | This time the model misses the split. It says each row has just one cloud. |
| 06:30.67 | D3 | Ask specifically how many clouds it sees per row. Now it reports two. Check that against the measurements. | Ask specifically how many clouds it sees per row. Now it reports two. Check that against the measurements. |
| 06:41.07 | D3a | Here are the well measurements that accompany those pictures. | Here are the well measurements that accompany those pictures. |
| 06:45.97 | D4 | On Signals, the reporter trace has two peaks. You can keep the main population, choose a group, or include all beads. | On Signals, the reporter trace has two peaks. You can keep the main population, choose a group, or include all beads. |
| 06:54.60 | D5 | Switch the heat map to bead counts. In B10, the signal is visible, but too few beads contributed for a concentration. | Switch the heat map to bead counts. In B ten, the signal is visible, but too few beads contributed for a concentration. |

## Curves

| In | ID | Display | Spoken |
|---|---|---|---|
| 07:05.67 | C1 | Open Curves. Each analyte has its own calibration. Look at that narrow teal strip for IL-5. | Open Curves. Each analyte has its own calibration. Look at that narrow teal strip for interleukin five. |
| 07:13.17 | C2 | Ask why the upper limit of quantification is so low. The Assistant points to standard well D2. | Ask why the upper limit of quantification is so low. The Assistant points to standard well D two. |
| 07:23.67 | C3 | That point sits well above the curve. Its recovery breaks the run of passing standards. The grey dashes show the fit without it. | That point sits well above the curve. Its recovery breaks the run of passing standards. The grey dashes show the fit without it. |
| 07:33.97 | C4 | Preview highlights that fit in blue. You decide whether to exclude the well. Record your reason and choose which curves it affects. | Preview highlights that fit in blue. You decide whether to exclude the well. Record your reason and choose which curves it affects. |
| 07:44.87 | C5 | Here the simulated error affects every analyte. Review the changes, confirm, and watch the range expand. | Here the simulated error affects every analyte. Review the changes, confirm, and watch the range expand. |

## Results and export

| In | ID | Display | Spoken |
|---|---|---|---|
| 07:56.17 | R1 | On Results, compare the concentration in the well with the value adjusted for dilution. Watch the same row change. | On Results, compare the concentration in the well with the value adjusted for dilution. Watch the same row change. |
| 08:04.60 | R2 | Switch from replicate means to individual wells. A greater-than sign gives you a bound. What about that dagger? | Switch from replicate means to individual wells. A greater than sign gives you a bound. What about that dagger? |
| 08:11.20 | R3 | Ask the Assistant. The analyte was detected, but the estimate falls below the lower limit of quantification. | Ask the Assistant. The analyte was detected, but the estimate falls below the lower limit of quantification. |
| 08:20.20 | R4 | Open Plots and pick IL-10. You can compare groups and check whether different dilutions agree after adjustment. | Open Plots and pick interleukin ten. You can compare groups and check whether different dilutions agree after adjustment. |
| 08:28.40 | R5 | Ask it to compare the stimulated and unstimulated groups. Read each dilution separately. Which samples actually contribute to the medians? | Ask it to compare the stimulated and unstimulated groups. Read each dilution separately. Which samples actually contribute to the medians? |
| 08:38.20 | R6 | Only quantifiable samples count here. The stimulated group reads higher. Notice how many unstimulated results fall below the quantifiable range. | Only quantifiable samples count here. The stimulated group reads higher. Notice how many unstimulated results fall below the quantifiable range. |
| 08:47.00 | R7 | On a separate test plate, a shift in classification makes bead identity uncertain. The program withholds those concentrations and tells you why. | On a separate test plate, a shift in classification makes bead identity uncertain. The program withholds those concentrations and tells you why. |
| 08:56.60 | R8 | Back on the demonstration plate, choose Export. Download the workbook, tables or figures. The report keeps open issues visible. | Back on the demonstration plate, choose Export. Download the workbook, tables or figures. The report keeps open issues visible. |
| 09:09.20 | R9 | Read the decision log. You can see the gate change you accepted and the reason you left out a standard. | Read the decision log. You can see the gate change you accepted and the reason you left out a standard. |

## Closing

| In | ID | Display | Spoken |
|---|---|---|---|
| 09:17.40 | E1 | The mean includes both wells. Follow A7 alone, from its adjusted concentration back to the curve, the signal and the beads. | The mean includes both wells. Follow A seven alone, from its adjusted concentration back to the curve, the signal and the beads. |
| 09:28.20 | E2 | Try it yourself with the demonstration plate in LegendPlex Analyzer. | Try it yourself with the demonstration plate in LegendPlex Analyzer. |

