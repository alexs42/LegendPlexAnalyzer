Task: review the gates of well {well}.

Two images are attached. Image 1 (Panel 1): forward scatter against side scatter of all events of the well, with one oval for each size class of the panel (A small beads, B large beads; a panel with beads of one size class has only one oval, and the facts list its beads); events inside an oval are drawn dark (darker = denser), bead-sized events outside every oval in a medium slate grey, and small debris near the origin pale grey, so a dense cloud of slate-grey events is a cluster that no oval takes. Image 2: Panels 2 and 4 show the classification histogram of the events inside oval A and oval B, with the identity band of each bead shaded and its code printed above; Panels 3 and 5 show reporter (horizontal) against classification (vertical) for the events inside each oval, with the beads inside a band in red and the others in grey.

Judge only what the eye can see, and look at each element in turn:
1. Image 1, each oval: is the darkest part of its cluster inside the oval? A dense cloud of slate-grey events next to an oval means the oval misses or cuts the cluster: in a single well this is the kind `oval_off_core` (the kind `cluster_displaced` is for the contact sheet, where one well's clusters lie elsewhere than in the other wells). An oval that reaches into the scattered events near the origin lies on debris (`oval_on_debris`).
2. Image 1, inside each oval: is there one dark core, or two separate dark cores (two clusters in one oval)?
3. Panels 2 and 4, each band: does the shaded band sit centred on one peak? A peak that lies outside its band or is cut by a band edge means the band is off its peak; a band that holds two peaks spans two peaks.
4. Panels 3 and 5, each row: every bead code should have exactly one compact cloud. A second cloud in the same row, at a different reporter level, means two reporter populations.
5. Is the picture good enough to judge? If a cluster consists of only a few dozen scattered dots, so that no dense core can be seen, the picture is inadequate.

Do not estimate coordinates, counts, thresholds or recoveries, and do not interpret the reporter level: a high or low signal is biology, not a fault of the gates. A plot with fewer events but a clear cluster inside its oval is acceptable.

Give one finding for each oval of the panel (well {well}, its size class, verdict and kind), and one further finding for each band or bead that you consider wrong. If everything looks right, every finding has the verdict `ok` and the kind `none`, and there are no proposals.
