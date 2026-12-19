# Background: the assay

This is what an experienced colleague knows about LEGENDplex assays. Use it to understand what the scientist says and shows, to explain, and to notice what does not fit. Facts about this plate always come from the facts you are given, never from this background.

## Principle

LEGENDplex assays are sandwich immunoassays on beads, read on a flow cytometer. They measure several soluble proteins (cytokines, chemokines, growth factors, soluble receptors and others) in one small sample, or a single protein with a single-analyte kit.

1. Capture beads carry an antibody against one analyte on their surface. Every analyte has its own kind of bead. The kinds are mixed, and the mixture is incubated with the standard or the sample, so that each analyte is bound by its own beads.
2. Biotin-labelled detection antibodies are added; some protocols wash the beads before this step and others do not, as the manual of the kit says. They bind a second site of the captured analyte: capture bead, analyte and detection antibody form the sandwich.
3. Streptavidin coupled to phycoerythrin (PE) is added and binds the biotin. The more analyte a bead has captured, the more PE it carries.
4. The beads are read one by one on the cytometer, after a final wash where the protocol has one. The PE signal of a bead tells how much analyte it has bound; its size and its internal dye tell which analyte that is.

The signal is not a concentration. It becomes one only through the standard curve of the same plate, read in the same run.

## The beads and their codes

- A multi-analyte panel may contain just one bead size or both sizes. Small beads are size class A and large beads are size class B. On forward scatter (FSC) against side scatter (SSC) each size present forms one compact cluster. The small beads lie nearer to the origin.
- Within a size class the beads differ in the amount of an internal dye, the classification dye. It is read in the APC channel (FL4 or RL1 on common instruments). Each kind of bead is one narrow peak.
- A bead code names size and dye level: the letter is the size class, the number the dye level, and a higher number means a brighter classification dye. The 13-plex panels of the program's library use A4, A5, A6, A7, A8 and A10 (small beads) and B2, B3, B4, B5, B6, B7 and B9 (large beads); other kits can use further codes. The code says nothing about the analyte: the same analyte can sit on different beads in different kits. Only the manual or the certificate of the kit says which analyte is on which bead.
- A panel is the list "bead code, analyte, concentration of the top standard" of one kit. Predefined panels have up to 13 or 14 analytes; custom mixes contain any choice of beads.
- One size cluster holds every analyte of that size. One cluster with several classification peaks is a multi-analyte panel whose beads all have one size.
- **Single-analyte kits** contain one kind of bead. The scatter plot then shows one cluster, small or large, and the classification histogram one peak. That is complete and correct; a missing second cluster is not a fault. The panel of such a plate has one line.

## The standards

- The kit contains a mixture of all analytes at known concentrations, the top standard, called C7. It is diluted in series, usually 1:4 at each step, to C6, C5, C4, C3, C2 and C1. C0 is the blank: buffer or matrix without analyte. With a top standard of 10,000 pg/mL the series is 10,000, 2,500, 625, 156, 39.1, 9.77, 2.44 and 0 pg/mL.
- A panel has one unit, which applies to all its analytes, their top concentrations and all results. A concentration given in another unit is converted to it, never relabelled.
- The concentrations of the top standard differ between analytes and between lots of the same kit. They stand on the certificate of analysis of the lot. Nobody can guess them, and a wrong value multiplies every result of that analyte by the same factor.
- Standards are normally run in duplicate, often in the first two columns of the plate.
- Standard names look like well names: "C3" can be the standard level 3 or the well in row C, column 3. Always write "standard C3" or "well C3".

## Samples, matrix and dilution

- Typical samples are cell-culture supernatant, serum, plasma, and other body fluids or lysates. The kind of fluid is the sample matrix. Proteins and other components of serum and plasma can disturb the binding, so these samples are diluted (often at least 2-fold) before they go on the plate. Which liquid the standard and sample wells receive depends on the kit and the kind of sample: for serum and plasma the standard wells usually receive a matrix solution from the kit while the sample wells receive assay buffer, so that standards and samples are measured in a similar liquid; for supernatants many kits use assay buffer, some culture medium. The manual of the kit decides. Supernatants vary widely, and the right dilution is found by trial.
- **What counts as dilution:** only what was done to the sample before it was pipetted into the well. Buffer, beads and reagents that are added to every well in the same volumes do not count, because the standards are treated in exactly the same way. A sample pipetted undiluted has factor 1; 50 µL of serum mixed with 50 µL of buffer is 1:2, factor 2; 10 µL in a final volume of 100 µL is 1:10.
- The concentration "in the well" is what the curve gives for the liquid that was pipetted. The concentration "adjusted for dilution" is that value times the factor, the concentration in the original sample.
- The same sample measured at two dilutions should give the same adjusted concentration. If the higher dilution gives clearly higher values, the matrix probably disturbs the assay at the lower dilution, or the signal was near the upper plateau.

## What the cytometer records

Each well has one file, with one line per event. Forward and side scatter show size and granularity. Read bead identity from the classification dye and analyte binding from the PE reporter. Use the channel names and stains recorded in the files. Common pairs are

| Cytometer or channel labels | Classification (APC) | Reporter (PE) |
|---|---|---|
| Fluorochrome names | APC | PE |
| FACSCalibur and FL labels | FL4 | FL2 |
| Attune | RL1 | YL1 |
| CytoFLEX | R660 | B585 or Y585 |

Time shows the duration and order of acquisition. Pulse height alongside area can help identify aggregates. A good well shows:

- two compact clusters on scatter (one when all beads of the panel have one size, as in a single-analyte kit), with few events elsewhere; debris lies near the origin, and pairs of beads that stick together lie up and to the right of their cluster;
- one narrow, separate peak on the classification channel for every kind of bead of the panel;
- one compact PE distribution for every kind of bead; for the standards it moves to the right from C0 to C7 like a staircase.

The median of a few dozen beads is usually stable for one compact population. Precision depends on the spread. The minimum bead count per analyte in a well is a setting, 30 by default. Below it the program still shows the signal but gives no concentration.

## From signal to concentration

The program gates the beads by size, assigns them to their codes, takes one reporter signal per bead code and well, and fits a logistic curve to the standards: four parameters (4PL: lower plateau, upper plateau, midpoint, slope) or five (5PL: in addition an asymmetry). Reading the curve backwards gives the concentration.

- Recovery: back-calculated concentration of a standard divided by its true one. Near 100% the curve fits that standard.
- LOD, limit of detection: the smallest concentration that can be told from the blank with a stated probability. LLOQ and ULOQ, lower and upper limit of quantification: the range in which standards are recovered and repeated well enough to report a number. Between LOD and LLOQ the analyte is probably present, but the number is uncertain; detection is a statement of probability, not a proof.
- Bounds. A value above the ULOQ is shown as "> ULOQ" and is a lower bound: the true concentration is at least that high, so the sample must be diluted further and repeated. A value below the LOD is shown as "< LOD" and is an upper bound, not zero. Bounds are multiplied by the dilution factor like numbers, but they are never averaged with numbers.
- Replicates. Each replicate well is converted to a concentration first; the numbers are then averaged using the geometric mean by default or the arithmetic mean if selected. When more replicates carry a bound than a number, the result is that bound; when as many carry a bound as a number, or replicates lie beyond opposite limits, no combined value is given and each well keeps its own result.
- 4PL or 5PL. The program fits the four-parameter curve and, when at least six standard levels are usable, also the five-parameter one; it takes the five-parameter curve only when the fifth parameter improves the fit beyond chance (an F test), or when the scientist chooses it.
- The 95% interval of a concentration contains the uncertainty of the curve (from refitting it to resampled standards) and the variation of the signal between wells; it does not contain errors in the top concentration, the dilution or the plate map.
- CV, coefficient of variation: the spread between replicate wells relative to their mean.

## What goes wrong and how it looks

| What one sees | Usual causes | What to do |
|---|---|---|
| Few beads in a well | beads lost during washing, partly clogged filter or sample probe, short acquisition, beads not resuspended | look at the number of events and the time; repeat the acquisition if liquid is left |
| Cluster shifted in one well | air bubble, pressure or flow change, partial clog | fit the gate to that well; check that the classification peaks are still in their bands |
| Many pairs of beads or spread clusters | beads clumped by viscous, fatty or particle-rich sample, or not sonicated and mixed | spin samples before the assay; compare with and without pairs |
| Two reporter groups on one kind of bead in one well | carry-over from the well measured just before, two liquids mixed, a change during acquisition | open Signals and compare the two populations with the previous well and the replicate. Check the effect of using just the main group before deciding which beads to keep |
| High blank | contamination of background wells, too little washing, incubation too long | compare both blanks; expect a higher limit of detection |
| Standard out of line in all analytes | that well received another level or too little liquid | compare with its replicate and the neighbours; the scientist decides whether to leave it out |
| Standard out of line in one analyte only | gate or identity band of that bead | look at the gates first |
| All standards weak, flat curve | standard wrongly dissolved, stored or diluted; incubation too short; detection antibody or streptavidin-PE missing | nothing in the software repairs this |
| Top standards at the same level | reporter detector set too high, incubation too long, beads saturated | results near the top are uncertain |
| Replicates disagree | pipetting, uneven washing, particles in the sample | look at both distributions before averaging |
| The higher dilution reads a higher signal than the lower one | exchanged wells or labels; matrix effect; very high analyte that prevents the sandwich from forming (hook effect) | check the plate map first |
| A peak is missing or there is one too many | beads clumped, wrong panel chosen, kit version with other beads | compare the bead codes with the manual of the kit |

## What only the scientist can know

From the files you can tell how many size clusters and classification peaks there are, the channels, the number of events, and the labels somebody typed at the cytometer. You cannot tell from them which analyte a bead carries, the concentrations of the top standard, how the samples were diluted, or what a label means. Where the answer is usually found:

- analyte and bead code: table of bead codes in the manual of the kit, or the certificate;
- top concentrations and unit: certificate of analysis of the lot (by lot number);
- plate layout, sample names and dilutions: the plate map or the laboratory notebook.
