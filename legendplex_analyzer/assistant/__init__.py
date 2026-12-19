"""The optional Assistant: a language model that looks at the same plots and facts as the operator.

The Assistant is off by default and the application works completely without it. When it is switched on, a task
(review the gates of a well or of the whole plate, review a standard curve, explain an item of review, summarise
the results, suggest dilutions, or answer a question about the current view) sends rendered plots and a block of
facts to the chosen model and receives an answer in a fixed form. The model can point things out and propose
actions from a closed list; the operator previews each proposal and applies or dismisses it. The model never
changes a number.

Modules: ``providers`` (the four ways of reaching a model), ``settings`` (user settings), ``context`` (facts),
``redact`` (names replaced by codes outside the user's network), ``ground`` (numbers in answers), ``tasks`` (the
exchange with the model), ``check`` (the model check on simulated cases), ``simcases`` (the simulated cases),
``routes`` (the HTTP routes) and ``prompts`` (the instructions, one Markdown file per task).
"""
