Typefaces of the figures that the server renders (PNG, SVG and PDF) and of the HTML report.

IBMPlexSans-Regular.ttf and IBMPlexSans-SemiBold.ttf
    IBM Plex Sans at weight 400 and 600, normal width. Family name "IBM Plex Sans".

IBMPlexSansCondensed-Regular.ttf and IBMPlexSansCondensed-SemiBold.ttf
    IBM Plex Sans at weight 400 and 600 and 75 % width, the condensed width of Plex, used in dense figures (the
    contact sheet, the small multiples of the curves, the results). Family name "IBM Plex Sans Condensed".

The four files are fixed instances of the variable IBM Plex Sans that the interface uses (web/fonts: Latin, Latin
extended and Greek, from @fontsource-variable/ibm-plex-sans), cut with fontTools because the figure library cannot
choose a weight or width inside a variable font, with the three character sets merged into one file per instance.
They hold the Greek letters of analyte names such as IL-1β, IFN-γ and TNF-α and the micro sign; all figures are
tabular, so numbers in columns line up. Exponents of decades are set as raised figures of the same type.
Licence: SIL Open Font License 1.1, see OFL-IBMPlexSans.txt.

Characters found in none of these files (for example the status marks) are drawn with DejaVu Sans, which comes
with the figure library.
