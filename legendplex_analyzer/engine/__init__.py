"""Analysis engine: from the raw event files of one plate to concentrations.

The engine works without any network access or language model. Its parts are:

- `fcs` reads event files, `importer` opens a folder and keeps the needed channels in memory;
- `channels` proposes which recorded channel plays which role;
- `panels` and `plate` describe the bead panel and the content of the 96 wells;
- `session` holds the state of an analysis and applies every change (an *edit*) through one function;
- `gating`, `signals`, `curves` and `quant` compute bead gates, reporter signals, standard curves and
  concentrations; `review` lists what deserves the operator's attention;
- `analysis` ties these together, with each stage cached on the inputs it depends on;
- `simulate` writes simulated plates with known truth for demonstration and testing.
"""

# The version of the automatic gating. Every automatic oval and band records it, so that a session saved with an earlier
# version is recognised and its gates can be placed again. Version 3 resolves closely spaced
# peaks and stores the plate residuals used to check each acquisition.
GATING_ALGORITHM = "gating 3"
