# LegendPlex Analyzer: The Assistant and Privacy

Version 0.1.0. Internal-use software of the Stanic Lab.

This guide is for the person who sets up the Assistant for a laboratory and who must be able to say exactly what leaves the computer when it is used. It covers the ways to connect a language model, the addresses and keys, the thinking settings, the model check, what is sent in each mode, the two guarantees that the application gives, where attached documents are stored, and the limits. How the Assistant is used during an analysis is described in section 15 of the [User Manual](USER-MANUAL.md).

## 1. What the Assistant is

LegendPlex Analyzer analyses the flow cytometry files of one LEGENDplex bead immunoassay plate on the operator's own computer. The Assistant is an optional side panel of that application in which a language model works with the operator. The model itself is not part of the application. It runs on a model server of the laboratory, or at an outside provider, and the application sends it requests.

The Assistant can explain results, review the pictures of gates and standard curves, prepare entries for the plate set-up from the operator's words, and read plate designs and kit certificates from attached files. It is switched off by default, and the application works completely without it.

Four rules hold in every mode.

- The Assistant changes nothing by itself. Every value it prepares waits until the operator accepts it, each proposed change can be reviewed before application, and accepted analysis edits can be undone within the history limits in section 14.3 of the User Manual.
- The application does not send raw FCS files to the model. It sends selected facts and, for some tasks, pictures of plots or content from design documents.
- The model never supplies a number of the analysis. The application computes every coordinate, count and concentration itself.
- The application requires a source before preparing an entry. A model can still suggest an incorrect value in its reply. Missing evidence may lead to a question or leave a field empty.

## 2. Summary: what leaves the computer

"Own network" means this computer or a private network address. "Outside" means every other destination.

| Mode | What is sent, and where | What the operator must do |
|---|---|---|
| Assistant unused (the default) | Plate analysis makes no model request. | Closing the panel does not erase its settings. Opening it with a ready provider can enable it again. |
| Only Excel or CSV tables selected for **Propose set-up** | Nothing. These tables are read on this computer without a model, even when no model is connected. | Review the prepared entries. |
| Model on the own network, names sent plainly (the default for the own network) | Facts about the open step, the conversation, plots when required, and selected design pages only for **Propose set-up**, to the model server. Sample names, groups, matrices, panel names and tube labels are sent as written. | Keep personal details out of names and out of the conversation if the server is shared. |
| Model on the own network, names coded | The same, with recognised names replaced by codes. | As above. |
| Outside provider (OpenRouter, Codex, Claude Code, or a model server with a public address) | The same content, with name coding enabled. Pictures can still contain readable names, to the provider over the internet. Every single request waits for the operator's **Send this**. | Read each preview, including every picture, before sending. |

In every mode the application leaves out file and folder names, the session name, the operator's name, notes and the reasons of decisions from the facts about the plate. The settings page conceals stored keys. The application keeps configured keys out of session records. Never paste a key into a message or an attachment.

## 3. Connecting a model

Switch on **Assistant** in the top bar, open the settings with the symbol in the heading of the panel (or with **Set up a model** when no model is set up), choose the **Model service**, complete its fields, and choose **Save and switch on**.

![The settings of the Assistant before a model is connected](img/17-assistant-settings.png)

*Figure 1. The settings of the Assistant before a model is connected. The model service is a model server, the field for its address is empty (the grey text is an example), and the two thinking controls stand at their defaults, Off for the conversation and Low for the checks of gates and curves. The buttons Save and switch on and Check this model are inactive while no address is entered.*

| Model service | Where requests go | What is needed |
|---|---|---|
| **Model server (OpenAI-compatible, for example vLLM)** | The own network, this computer included; the internet if the address of the server lies there | The address of the server |
| **OpenRouter (hosted models on the internet)** | The internet | An OpenRouter access key |
| **Codex (command-line program, your own sign-in)** | The internet | Codex installed and signed in |
| **Claude Code (command-line program, your own sign-in)** | The internet | Claude Code installed and signed in |

Reviews of gates and curves send pictures and need a model that reads images. Conversation on these steps can include plots. A results summary also sends a plot. Follow-up requests can add pictures on other steps.

### 3.1 A model server on the own network

Any server that offers the chat-completions protocol defined by OpenAI (the paths `/v1/models` and `/v1/chat/completions`) can be used. An example is vLLM, an open-source server for language models, running a vision-language model on this computer or on a server of the laboratory.

- **Address.** Enter the address in the field **Address of the model server**, for example `http://localhost:8000/v1`. A short form such as `server-name:8010/v1` is accepted; the application adds `http://` when the scheme is missing and `/v1` for requests when the address does not already end in `/v1`. Type `https://` explicitly for an encrypted connection.
- **Model.** **The model the server offers** uses the first model that the server lists.
- **Access key.** A key is needed only if the server requires one. A key belongs to the address for which it was entered (scheme, host and port). When the scheme, host or effective port changes, the key is asked for again.
- **Location.** The application judges the location from the addresses to which the name of the server resolves. The names `localhost` and `ip6-localhost` are local. If all addresses are loopback, private or link-local, or in `100.64.0.0/10`, the application classifies the server as local and the connected badge reads "stays on your network". A server on that network can be a separate computer and can forward requests. Other addresses, including unresolved names, are treated as outside. A connected outside provider shows "leaves this computer". A failed connection can show "No model connected". The settings file can mark a server as outside. It cannot mark a server as inside the network when its address is not.
- **Names.** On the own network, names are sent as written by default. The key `names` under `assistant` in the settings file `config.yaml` takes the value `plain` (the default) or `codes`; with `codes`, the same coding is used as for an outside provider.

### 3.2 OpenRouter

OpenRouter is a commercial service that forwards requests to models hosted by other companies.

- **Access key.** The key is read from the environment variable `OPENROUTER_API_KEY` if set, otherwise from the settings.
- **Address in the packaged application.** In the packaged application for Windows and macOS, the settings of this service also contain the field **OpenRouter API address**, which is empty at first. Paste the official API base address of the service, `https://openrouter.ai/api/v1`, and save before choosing a model. No other address is accepted for this service.
- **Models.** The OpenRouter list contains models advertised as accepting images. Prices per million tokens appear where available. A saved list can be reused without an expiry date. Choose **Load models** and review the outside request before fetching the list again.
- **Data handling.** By default, model requests ask OpenRouter to deny data collection and require support for the requested parameters. This is a routing request. Verify any retention requirements separately. If no host of a model meets this condition, the request fails with a message. Another model can then be chosen, or data collection can be allowed in the settings file.

### 3.3 Codex and Claude Code

Codex is the command-line program of OpenAI and Claude Code the command-line program of Anthropic. Both are used with the operator's own sign-in, which can be a subscription or a metered account. Install the program and sign in once in a terminal (`codex login`, or start `claude`). The application finds the program by its name on the search path; another program can be named only in the settings file on disk, not from the interface.

The application runs each program without a window, in an empty temporary folder that is deleted afterwards, and without saving a session of that program.

- **Codex** runs read-only and may not ask for more permissions, so that it cannot change or create files, and commands that it runs cannot reach the network. The model and the reasoning effort are those of the operator's own Codex settings. Codex could still read files that the user account can read, although it is instructed to work only from the text and pictures it receives. See section 10.
- **Claude Code** runs without tools, without the extensions, instruction files and automatic memory that the operator may have configured, and with the application's own instructions. The model can be chosen in the settings. The program can add information about the environment and the signed-in account to the first message it sends to its provider.

Both programs receive only a short list of environment variables. Access keys that would bill a metered account are left out, but the sign-in still determines billing. If a program is signed in with an access key instead of a subscription, the settings page says that every request is billed to that key.

### 3.4 Where the settings are kept

The settings of the Assistant, including any access keys, are kept under the key `assistant` of the file `config.yaml` in the settings folder: `%APPDATA%\legendplex-analyzer` on Windows, `~/.config/legendplex-analyzer` elsewhere, or the folder named by the environment variable `LEGENDPLEX_ANALYZER_CONFIG`. Outside Windows, `XDG_CONFIG_HOME` can replace `.config`. The writer requests owner-only access on systems that support Unix permissions. Check access to existing files and Windows folders separately. An OpenRouter key supplied only through the environment need not be in the file. The settings page shows only whether a key is set. Back up this folder privately, and do not copy it to a shared drive.

## 4. Thinking settings

Many models can reason at length before they answer. More thinking can increase time and cost without improving the answer. The settings hold two controls for each model service.

| Control | Default | Used for |
|---|---|---|
| **Thinking in the conversation** | **Off** | Conversation and design-document proposals |
| **Thinking when checking gates and curves** | **Low** | The reviews of gates and curves and the other quick tasks |

Each control has four levels: **Off**, **Low**, **High** and **Most**. The level is translated for each service.

- **Model server.** Off switches thinking off through the chat template of the server; the other levels switch it on and set the reasoning effort. If the server identifies an unsupported field, the application can retry without it, and this is noted with the answer.
- **OpenRouter.** The application selects an available effort for the requested level. If thinking is compulsory, Off requests the lowest listed effort or uses the model default. A model without reasoning support can ignore the setting. Check the level reported with the answer.
- **Codex.** The reasoning effort of the operator's own Codex settings always applies.
- **Claude Code.** Off switches thinking off; Low, High and Most request `low`, `high` and `max` respectively.

For the model server and OpenRouter, the default output budgets requested are 6,000, 16,000, 32,000 or 64,000 tokens long at the four levels, and the sampling temperature is 0. The line under a live model answer gives the model, reported thinking level, time and destination when available.

## 5. The model check

A model that reads plots well today may read them poorly in another version, with another server setting or at another thinking level. The model check measures this before the laboratory relies on a model's reviews. Run it after connecting a model, and again whenever the model, its version or the thinking level changes.

**How to run it.** Choose **Check this model** in the settings. The check sends a built-in set of simulated cases with known answers through the review tasks with different combinations of facts and pictures. For an outside provider, each request of the check is previewed and waits for **Send this**, and the check can incur charges against the account. The ordinary task cost limit does not apply.

**What it contains.** The set holds 24 cases. Twelve are clean, among them look-alikes that are harmless but resemble defects: a valid well with 45 beads per analyte, tilted clusters, heavy but harmless debris, an oval slightly off-centre that still holds the whole core, and a noisy but acceptable curve. Twelve are defects, from obvious to subtle, and three of these are visible only in the picture because the facts look normal. The expected answers and the application's own verdicts are never shown to the model.

**The four arms.** The first three comparisons use all 24 cases. The fourth uses 20, giving 92 assessments in all. Each comparison has one line.

| Line in the result | What is judged | What it shows |
|---|---|---|
| **Rules alone:** | A separate set of simplified rules applied to the facts without a model | The baseline |
| **Facts without pictures:** | The model with the facts but without pictures | What the model finds from numbers alone |
| **Facts with pictures:** | The model with facts and pictures | The performance that counts; the verdict is computed from this line |
| **Pictures exchanged:** | The model with the facts of each paired case and a picture with the opposite answer | Whether an alarm follows the picture or the facts |

**Scoring.** A defect normally requires **Check** or **Problem** with the expected kind and location. In the case with too few events, **Cannot tell** with the correct finding of an inadequate picture also counts as found. A misplaced or wrong alarm, a miss, an abstention and an invalid answer are counted separately. Any **Check** or **Problem** on a clean case is a false alarm. The 95% Wilson intervals cover sensitivity, specificity and the proportion following the exchanged picture. Specificity excludes invalid and abstaining clean replies. The verdict counts false alarms against all clean cases.

**The verdict.**

| Verdict | Condition, for the line "Facts with pictures" | How to use the model |
|---|---|---|
| can screen gates | At least 10 of 12 defects found, at most 2 of 12 false alarms, at least 23 of 24 answers valid, and at least 2 of the 3 defects visible only in the picture found | Its reviews of gates and curves can serve as a second look at a plate. The operator still decides every item. |
| use for explanations only | At least 22 of 24 answers valid and at most 4 of 12 false alarms | Use it for explanations, summaries and the plate set-up. Do not rely on its reviews of gates and curves. |
| not reliable | Any other result on a complete set | Choose another model or thinking level, and check again. |

**Reading beyond the verdict.** Fewer than 12 clean cases or 12 defects give “too few cases for a verdict”. Compare the counts with and without pictures and with the simplified rules. Equal totals can conceal different misses. The exchanged-picture check counts alarms and cannot establish whether the model examined an image. With twelve cases per class the intervals are wide. The check cannot establish performance on laboratory plates or rank closely matched models.

The results are stored in the folder `model_check` of the settings folder. The line under the heading of the Assistant shows the latest result with pictures that is among the 500 most recent records and matches the service, model identifier, requested review thinking level and prompt versions, for example "Model check: 10 of 12 defects found, 1 of 12 false alarms. Verdict: can screen gates." When no such result matches, the line reads "This model has not been checked yet."

## 6. Exactly what is sent

### 6.1 The content of a request

A model request can include the following parts, depending on the task.

1. **Background.** A fixed text about the assay, about the application and its five steps, and about the rules of the Assistant. It contains nothing about the plate.
2. **Facts.** Short lines of the form `key = value`, computed by the application from the analysis, for example the reported signal of one bead in one well. Text that comes from files or from the plate map, such as sample names or the labels typed at the cytometer, is quoted as data, and the model is instructed never to follow instructions found in it.
3. **The conversation.** For conversation, the operator's message, up to six earlier exchanges, and a summary of the entries that still wait for agreement.
4. **Pictures,** for some tasks only.
5. **Design pages,** only for the task **Propose set-up** (section 8).

Which facts and pictures are sent depends on the step that is open and on the task.

| Where and what | Facts | Pictures |
|---|---|---|
| Conversation on the Plate step | The panel, including what stands in its form but is not applied yet; the selected wells; one line for every well (type, standard level, name, group, sample matrix, dilution, calibration set, label typed at the cytometer); what the files show (bead sizes, classification peaks, bead codes that fit, matching library panels, channels); what is still missing | None |
| Conversation on Signals and Results | The selected well, analyte or sample and the results around them; open review items | None |
| Conversation and reviews on Gates | The same kind of facts for the open well | The scatter plot with its ovals and the classification plots of the well, or the contact sheet |
| Conversation and reviews on Curves | The curve, its limits and recoveries | The plot of the curve shown |
| Review of all wells | As for one well | One contact sheet, then two pictures for each well with a non-empty type and recorded events, several wells in parallel |
| Summary of the results; dilutions for a repeat | The results by analyte, or the results of samples measured at several dilutions | The summary includes a results plot. The dilution task starts without a picture. |

A question about named wells can replace the usual view facts with measurements for those wells. On Plate a set-up instruction can instead use the plate description. A group comparison on Results can use group facts. The program checks particular targets and numbers, without validating every claim in the reply. Follow-up requests can add gate or curve plots on any step.

### 6.2 What is always left out

For every provider, the application leaves out of the facts: file and folder names, the session name, the operator's name, notes, and the reasons of decisions. It also screens session and operator names that are dictated in the conversation. Free text can still carry identifying wording that the screening does not recognise, so keep personal details out of the conversation.

### 6.3 Coding of names for outside providers

An outside destination always receives coded text. The application replaces sample names, groups, matrices, calibration sets and custom panel names by codes, and it sends the coded reading of a tube label. The same rules apply to new messages, earlier questions and answers, drafts, prepared entries and names read from files. The table of codes stays on this computer, and the application restores the original words in the reply for display. An answer that was produced with coded names is marked "names replaced by codes".

Coding reduces how much identifying text has to be checked. It is not the guarantee. In the verification of this version, the replacement of identifiers by codes left 29 of 264 test identifiers readable. An ordinary word can be a surname, and an identifier can look like a well or a measurement. Coding can also hide a number that the model needs, so give quantities with their units, such as "381 pg/mL" or "1:20".

### 6.4 After sending

For a live answer with model requests, **What was sent** shows each request to the model separately, with the instructions, the earlier messages sent along, the waiting entries sent along, the message with its facts, and the pictures. A direct table reading has no model request. Reloading the page can restore up to 20 exchanges from memory, without this viewer. Only the current questions are retained. Stopping the service ends the conversation. **New conversation** clears the conversation and the waiting entries at once. Changing the model service or its address starts a new conversation, and nothing said with the earlier service is sent to the new one.

## 7. The two guarantees

The application gives two guarantees that do not depend on the model behaving well. Both were tested when this version was verified.

### 7.1 Saving requires agreement, and earlier values require Keep

Each prepared value is linked to its source: a numbered message of the operator, a confirmation, a form, the files, the library, or a page of a document. **Accept all** saves the current entries, including readings from selected documents. A value that was prepared from an earlier message is not saved by **Accept all**. It is listed under "Prepared before your last message: still right?" beside the message that supplied it, and it requires a separate decision to keep it, using **Keep** or **Keep all** or answering the current Keep question. A reply of the model cannot turn an earlier value into a current one. This prevents a value that the operator has since corrected from being saved unnoticed.

A plain "yes" counts as agreement only in narrow cases: it accepts the current entries when no question is open, it answers the Keep question when that question was the last thing shown, and it confirms a question of the application that listed the field, the value and every affected well. The displayed entries and plate must still match. Use the buttons if any pending field is marked as a picture reading. A "yes" to an ordinary question of the model prepares and saves nothing.

In the verification, no superseded value was saved in 6,000 generated conversations, 600 comparison cases, 600 cases involving older questions and 5,040 replayed decisions. The tests also covered 520 freely worded questions about 26 kinds of entries with five types of simulated reply, 40 confirmations that specified the entry, value and wells, and 300 cases that distinguish the dilution of samples from that of controls, all of which passed. In a replay, answering "yes" to 19 ordinary questions of a model prepared or saved nothing. In 20 live exchanges, a language model running locally produced replies that led to the correct set-up of two plates of 20 wells; each plate needed two **Keep all** decisions and no manual edits.

### 7.2 Every request to an outside provider is reviewed and sent by the operator

Every request to a provider outside the own network waits for **Send this**. There is no setting to skip this step.

- The preview shows the exact request: for a model server, the exact body that will be sent, with the instructions, facts, earlier messages, waiting entries, the message and any pictures. For a command-line program, it shows the input that the application gives to that program; the program manages its own connection to its service.
- Words and numbers from the operator's messages, entries or file names that are still readable in the request are highlighted, so that they can be checked for identifying details.
- **Send this** releases only the request on screen. **Edit** returns to the message without sending. A request that changes after its preview needs a new decision, and the application then reports "The request changed or its approval expired. Review it again."
- The rule covers follow-up requests, requests for more facts, repeated attempts, the model check, each request of a review of all wells, and the request for the list of models of an outside server.

In the verification, all 300 requests to simulated recipients, 75 for each of the four ways of connecting, exactly matched the content approved with **Send this**, and none arrived unconfirmed. For the two command-line programs, this check covers the input that the program received, not what the program itself then transmitted.

## 8. Design documents

The Assistant can prepare the plate map and the panel from a plate design or a kit certificate: PDF, PowerPoint (`.pptx`), Word (`.docx`), Excel (`.xlsx`), CSV, and photographs in PNG or JPEG format.

**Reading takes place on this computer.** Attaching and inspecting a file sends nothing. The application extracts the text, the tables and the pictures, and discards the uploaded file after extraction. Selecting a file name shows this local reading. Excel and CSV tables are turned into entries by the application's own readers without any model, even in a selection that also contains other files.

**What Propose set-up sends.** For the ticked files other than Excel and CSV, **Propose set-up** sends the operator's message, the task instructions, the extracted text, the rows of tables and the available pictures to the model chosen in the settings. Each PDF page normally contributes one picture. The original files are not sent. The pages carry anonymous labels, the names and paths of the attachments are left out, and plate grids that the application recognised are read locally and kept out of the request text. **Ask** and the review tasks do not attach pages.

**What remains visible.** The same coding as for messages is applied to the extracted text when the destination is outside (or when `codes` is chosen for the own network). The application cannot recognise every name in a design, and words inside pictures, including the picture of a PDF page, are sent as they are. A plate grid that was kept out of the text can still be legible in the picture of its page. For an outside provider, inspect **Design pages**, the exact request and every picture before **Send this**. If in doubt, cancel and use a cleaned copy of the document or a model on the own network.

**How readings become entries.** A value from a document needs printed text for that particular field and target. The application compares the readings from tables, prose, other pages and the model before it prepares an entry, and it compares quantities after unit conversion. When the readings disagree, when a bead code has several analytes or an analyte has several codes, or when a value was seen only in a picture, the field is listed under **Not filled** with its reason and is left unchanged by **Accept all**. An explicit statement of the operator in the message takes precedence, and the difference is reported. A document cannot confirm a kit lot or leave a standard out.

**Where the extracted copies are stored.** The application stores the extracted text, tables and pictures, with the display name of the file, unencrypted in the subfolder `documents` of the session folder. Camera details are removed from saved pictures. Protect the sessions folder as the original design would be protected. **Remove** deletes a saved reading; the conversation, prepared entries, accepted edits and log records stay. The numerical session file needs no attached documents when it is reopened.

**Limits.** Up to eight files can be attached, each at most 12 MiB. A file with more than six PDF pages or eight slides, saved Word pages or worksheets is refused. Each file is limited to six pictures and 24,000 characters of extracted material. The selection is limited to six pictures in all and 24,000 extracted characters from files other than direct tables. Instructions, facts and the message are additional. Encoded pictures are limited to 12 MiB per file and selection. A provider may accept fewer pictures. In the Windows check the model accepted four and refused five. Pictures are reduced to at most 1,440 pixels on the longer side. A table can have up to 512 rows and 64 columns. Older Office formats (`.ppt`, `.doc`, `.xls`) must be converted first.

In the verification, saved entries were compared with an answer key after **Accept all**. Across these checks no wrong value was saved, and a share of the expected fields stayed open for the operator: 23.46% of 204,303 fields in 2,816 trials with scripted replies, and 28.68% of 3,316 fields with a live model on 48 new files. Across nine independently supplied files, all 407 expected entries were saved, together with 85 additional correct entries, and ambiguous bead assignments in two files were withheld. In the packaged application, all seven kinds of document were read together; with a live model, 2 of 21 fields stayed open, both of them dilutions shown only in pictures, and the tables alone supplied all eight of their expected fields without a model. In these checks a dilution typed by the operator took precedence over the printed one. A shared misreading, an incorrect certificate or an incorrect typed correction can still lead to a wrong value. Handwriting was not tested, and these results do not predict the accuracy on a laboratory's own documents.

## 9. The record of what the Assistant did

The application attempts to record each exchange beside the decision log. For model requests this can include the task, service, model, thinking level requested and reported, destination, text sent, pictures by kind and checksum, up to 20,000 characters of each reply, prepared entries, reported use and cost, and time. Direct table readings have no model reply or token use. An exported session includes the saved record. Check the decision log for later acceptance. Applied entries and proposals appear there with the source "assistant".

The section "Use of the Assistant" in the exported report states which tasks the Assistant performed, which models and thinking levels it used and how many active edits have the source "assistant". One edit can include several entries. If the Assistant was not used, the report says so.

If any requests went outside the laboratory’s own network, the report names each kind of outside provider, gives the number of requests sent to each and states that sample and group names were replaced by codes. Names in pictures can remain visible. For a command-line provider the count covers requests passed to the program. If all requests stayed on this computer or the laboratory’s own network, the report says so. The workbook gives the same account on the sheet "Read me".

## 10. Costs and limits

A server on the local network can still incur charges. Check the terms of the service. OpenRouter can charge by token, and cached prices can be out of date. The command-line providers can use a subscription or a metered key.

The following limits are defaults under the key `assistant` of the settings file.

| Limit | Default |
|---|---|
| Time for one request to the model | 300 s |
| Time for one task, including all its requests | 900 s |
| Requests in parallel during the review of all wells | 4 (2 for Codex and Claude Code) |
| Cost of one task (OpenRouter only) | 0.25 US dollars |

The application checks reported costs between calls in an ordinary OpenRouter task. Charges are added after a call. Parallel work and retries within a call can take the total above the threshold by an amount the program does not bound. The model check has no such task budget.

The following limits of the Assistant should be known to everyone who uses it.

- **A model can be wrong.** Explanations and reviews are opinions of a language model. The review items, limits and statuses of the application do not depend on them.
- **The recognition of free wording is fallible by design.** The application therefore displays every change before acceptance and requires **Keep** for earlier values. Check each value, unit and well.
- **Coding of names is incomplete.** It left 29 of 264 test identifiers readable. The preview is the safeguard.
- **Pictures are sent as they are.** Names inside pictures and rendered pages are not covered.
- **Codex has read access to the account's files.** The Codex program runs read-only and is instructed to use only what it receives, but it could read other files that the user account can read and include their contents in a request to OpenAI. Use Codex only on an account that holds nothing that must not leave the computer.
- **Command-line programs manage their own connection.** For Codex and Claude Code, the preview shows what the application hands to the program. The application does not observe what the program then transmits.
- **The model check uses simulated cases.** It does not predict the performance of a model on the plates of a particular laboratory.

## 11. A set-up checklist for the laboratory

| Step | Done when |
|---|---|
| Decide whether data may leave the computer at all | The laboratory's rule is written down. If the answer is no, leave the Assistant off or use a server verified to run entirely on this computer without forwarding data. |
| Connect the model | The badge beside **Assistant** reads "stays on your network" for a local server, and a first question receives an answer. |
| Decide how names are sent on the own network | The key `names` is `plain` or `codes` in `config.yaml`. |
| Run the model check | The verdict is recorded, and the users know whether the model can screen gates or serves for explanations only. |
| Set the thinking levels | The level used for the checks is the level at which the model check was run. |
| Protect the folders | The sessions folder (which holds extracted design documents and the record of the Assistant) and the settings folder (which holds access keys) are readable only by their owner and are backed up privately. |
| Instruct the users | Every user knows the two guarantees: earlier values need **Keep**, and every request to an outside provider needs **Send this** after the preview was read. |
