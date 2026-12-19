# LegendPlex Analyzer documentation

LegendPlex Analyzer is internal-use software of the Stanic Lab that turns the flow cytometry files of one LEGENDplex bead immunoassay plate into concentrations. Seven documents describe it. They are listed in the order in which a new reader is likely to need them: the first four concern work with a plate, and the last three concern the installation and maintenance of the application.

## Working with a plate

[Quick start](QUICK-START.md) is for an operator who opens the application for the first time. It answers how to install and start the application, how to walk through the five steps on the simulated demonstration plate, how to read the marks in the results and how to export them.

[User manual](USER-MANUAL.md) is the operating guide for laboratory staff who analyse plates. It answers what the assay measures and what the application computes, how to prepare the files, what each page shows and what it leaves to the operator, what every status and mark means, how to check an analysis before results are reported, and what to do when something does not look right.

[Assistant and privacy](ASSISTANT-AND-PRIVACY.md) is for the person who sets up the optional Assistant, a side panel that works with a language model, and for the laboratory manager who decides whether it is used. It explains how to connect and check a model, what the application sends in each mode, which guarantees it gives and where it stores attached documents. The exported report says whether the Assistant was used and whether all requests stayed on this computer or the laboratory’s own network. For outside requests it gives the count by kind of provider and states that sample and group names were replaced by codes.

[Methods and validation](METHODS-AND-VALIDATION.md) is for scientists who assess a result or describe the analysis in a manuscript. It answers how events become concentrations, how the limits of detection and quantification and the intervals are obtained, how the implementation was verified and what its known limits are, and it ends with a methods paragraph and references.

## Installing and maintaining the application

[Installation and administration](INSTALLATION-AND-ADMINISTRATION.md) is for the person who installs the application and looks after it. It answers what each kind of computer needs, how to install and start the application, where sessions and settings are stored, how to back them up and restore them, how to update and remove the application, how to configure the Assistant, how to run a batch from the command line, and how to diagnose a failed start.

[Technical reference](TECHNICAL-REFERENCE.md) is for maintainers, analysts and developers who integrate the application with other software. It answers which source files implement each function, what the session file and every input and export format contain, which values each analysis setting accepts, how statuses and review items are defined, how answers of the Assistant are checked, and which requests the local service accepts and how to interpret the saved record of a request.

[Building and releasing](BUILDING-AND-RELEASING.md) is for the maintainer who prepares a release. It answers how to run the tests, how to build the desktop distributions for Windows and macOS, how to verify and accept them on each platform, and how to add a panel to the library.
