# How the analysis was checked

**All 1,196 automated tests passed.** They covered file import, bead selection, concentration calculations, saving and reopening analyses, exports and the Assistant, which proposes changes from messages and attached documents. All 1,161 tests that needed no browser also passed in the packaged application.

## Simulated plates

Each well is a compartment on a plate. It contains beads, particles that capture the substances being measured. The classification signal identifies the bead type. The reporter signal reflects the amount captured. Simulations supplied known bead identities and concentrations across five instrument settings and 1 to 14 bead types.

Each comparison covered one bead type in one well. A large error meant that the count or median (middle) reporter signal differed from truth by over 20%, or that over 20% of assigned beads belonged to another type. An error escaped detection if the application neither withheld the result nor raised a **review item**, a warning covering that well or bead type.

- Tests of steady shifts, drift, abrupt changes and broader classification peaks found no undetected large errors in 525,000 comparisons across 3,500 plates, including undisturbed plates.
- On 2,100 plates, pulses and abrupt shifts affected 3% to 100% of the measurement period. No large error escaped detection in 238,000 comparisons or after 1,820 refits, which recalculated the bead selection boundaries. The application declined 77 further refits.
- A separate test found no undetected large errors in 116,100 comparisons or 1,152 refits. On 1,400 undisturbed plates, the initial analysis raised no identity warnings and withheld no results for uncertain identity.

## Public measurements and exports

The [public measurements](https://doi.org/10.25442/hku.12858269.v1) comprised 292 files from six plates measuring 6, 11 or 13 substances. All 91 bead assignments across eight analyses agreed with the deposited reports. None of 3,254 results raised an identity warning or was withheld for uncertain identity. Four grouped warnings concerned counts of bead type B2. For 1,064 paired concentrations, the median ratio of the application’s value to the deposited value was 0.97. True concentrations were unknown.

Independent calculations from raw measurements and saved bead selection boundaries reproduced 1,248 results on each of two simulated plates. All 298,164 comparisons passed. Exported tables, workbooks and reports matched displayed results across 12 states including edits, undo, redo and reopening.

## The Assistant’s two guarantees

**Saving requires agreement.** The Assistant links each proposed value to its source, such as a message or a page of a document. **Accept all** applies the current entries. Earlier values require a separate **Keep** decision.

Tests covered 520 freely worded questions about 26 kinds of entries, such as sample names and dilutions, with five types of simulated reply. Another 40 confirmations specified the entry, value and wells. All 300 cases distinguishing sample from control dilutions passed. No superseded value was saved in 6,000 generated conversations, 600 comparison cases, 600 cases involving older questions or 5,040 replayed decisions.

**Each request outside the local network requires approval.** All 300 requests to simulated recipients, 75 per connection method, exactly matched the contents approved with **Send this**. None arrived unconfirmed. For requests passed through another application, the check covered only the input it received.

In 20 live exchanges, a language model running locally generated replies that helped set up two 20-well plates correctly. Each needed two **Keep all** decisions and no manual edits. Answering “yes” to 19 ordinary model questions in replay prepared or saved nothing.

## Plate designs and kit certificates

The checks compared saved entries with an answer key after **Accept all**. One field is a single entry, such as the dilution for one well. An open field is an expected entry that remained unfilled.

* In 2,816 trials with scripted replies, 47,934 of 204,303 fields stayed open (23.46%). With a live model on 48 new files, 951 of 3,316 stayed open (28.68%).
* Across nine independently supplied files, all 407 expected entries were saved, along with 85 additional correct entries. Two files contained ambiguous bead assignments. Those assignments were withheld.
* In the packaged application, all seven document types were read together. With a live model, 2 of 21 fields stayed open (9.52%). Both were dilutions shown only in pictures. A deliberately conflicting reply left 3 of 21 open (14.29%). In both checks the operator’s typed dilution took precedence over the printed one. The tables alone supplied all eight expected fields without a model.

Across these checks, **no wrong value was saved**. A shared misreading, an incorrect certificate or an incorrect typed correction can still lead to a wrong value. Handwriting was untested. The results do not predict accuracy on laboratory documents.

## Known limits

**Quantifiable** means within the accepted reporting range. On 1,380 additional plates, **3 of 147,600** comparisons had undetected count errors or mixing above 20%. One followed a short disturbance and two followed repeated disturbances. All three were quantifiable. No reporter signal error above 20% escaped detection.

On the 2,100 disturbed plates, **377 of 15,035 (2.51%)** quantifiable sample concentrations differed from truth by over 20% without a matching review item. Separate tests found **141 of 9,144 (1.54%)** on 950 plates and **142 of 30,857 (0.46%)** in another set. Misses clustered near the lower reporting limit and the upper shoulder, where the curve relating signal to concentration flattens. Small signal changes there can imply large concentration changes. The simulations share assumptions with the analysis, so these rates cannot predict accuracy on laboratory samples.

Recognition of free wording is fallible by design. The application displays every change before acceptance and requires **Keep** for earlier values. Check each value, unit and well. Replacing identifiers with codes left 29 of 264 test identifiers readable. Inspect each preview before choosing **Send this**.

The packaged application passed its built-in self-test. Installation and first-opening warnings were untested. Two other editions were inspected without running them.
