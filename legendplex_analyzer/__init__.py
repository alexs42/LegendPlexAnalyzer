"""LegendPlex Analyzer: from the raw FCS files of one LEGENDplex bead immunoassay plate to concentrations.

The application gates the beads, measures the reporter signal of every analyte in every well, fits the standard
curves, derives the limits and reports concentrations in the well and adjusted for dilution. It runs locally and
works without any language model; an optional assistant can review plots and propose edits that only the
operator can apply.
"""

__version__ = "0.1.0"
