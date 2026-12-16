# Creating an HTML Form

A tool-agnostic, human-readable guide to creating an HTML form (htmlformentry) in the PIH EMR.
Written so the process can be repeated by a developer or any AI assistant.

## Reference docs
- [README-htmlforms.md](README-htmlforms.md) — catalog of the shared forms in this repo
- [content/configuration/backend_configuration/pih/htmlforms/documentation/README.md](content/configuration/backend_configuration/pih/htmlforms/documentation/README.md) — tooling for per-form documentation CSVs and Playwright E2E specs (`hfe-csv-docs.skill.md`, `hfe-e2e-specs.skill.md`, `inventory.py`)
- `openmrs-module-initializer` readme/htmlforms.md — how Initializer loads forms from config
- `openmrs-module-htmlformentry` — the HTML Form Entry module source (tag reference)

## Where the pieces live

A new form usually touches several repos. Paths are relative to the workspace root.

| Piece | Where |
|---|---|
| Form XML | `<site>/content/configuration/backend_configuration/pih/htmlforms/` (site-specific) or `pihemr/content/configuration/backend_configuration/pih/htmlforms/` (shared) |
| Shared subforms (header, provider/location/date) | `pihemr/content/configuration/backend_configuration/pih/subforms/` |
| Encounter type | site `content/content.properties` (`var.encounterType.<name>.uuid=...`) and site `content/configuration/backend_configuration/encountertypes/*.csv`; a Java constant in `pihcore/api/src/main/java/org/openmrs/module/pihcore/<Site>ConfigConstants.java` if Java code refers to it |
| How the encounter shows on the visit page (view/edit, sections) | `pihemr/content/configuration/backend_configuration/pih/scripts/visit/encounterTypeConfig.js` |
| How the form is launched (visit action, location tag, privilege) | `pihcore/api/src/main/java/org/openmrs/module/pihcore/apploader/CustomAppLoaderFactory.java` + `CustomAppLoaderConstants.java` (note: the CALF is in **pihcore**, not mirebalais) |
| Visit action label | `pihemr/content/configuration/backend_configuration/messageproperties/messages_en.properties` (`pih.task.<name>`) |
| Location tags | `pihemr/content/configuration/backend_configuration/locationtags/locationtags.csv`; assigned to locations in the site's `locationtagmaps/*.csv` |
| Concepts | OCL (PIH source, usually cloned from CIEL). To check what is already in the dictionary, search the site's `htmlforms/documentation/full concept mappings_<date>.csv` |
| Form documentation | site `htmlforms/documentation/<form>.csv`, `_section_to_form_mapping.csv`, `_availability.e2e.md`; E2E specs in site `e2e/specs/<form>/` |

## Steps

### 1. Gather the requirements
- Read the Jira ticket, its parent epic and linked tickets. Note the requested location, who fills in the form, and whether it is filled in once or several times.
- Open the linked paper form (often a PDF on SharePoint) and any design mockup.
- Do not copy real patient data into tickets, prompts or examples. Use blank forms and mockups with made-up data only.

### 2. Find a similar existing form to copy
- List the site's forms (`ls <site>/content/configuration/backend_configuration/pih/htmlforms`) and look at forms recently built for the same program or ward (`git log` on the folder).
- Check the site's `documentation/_section_to_form_mapping.csv` to see each form's type (entry form or section), encounter type and form UUID.

### 3. Decide: single form or multi-section form
- **Single form:** one XML, one encounter, edited as a whole. Example: `sl/.../htmlforms/pacuFollowup.xml`.
- **Multi-section form:** use this when parts are filled in at different times and each part should be saved and edited on its own. It is made of:
  - a **parent form** that only records provider/location/date, built on `pih/subforms/encounter-with-sections.xml` (example: `sl/.../htmlforms/ancIntake.xml`);
  - one **section form** per part, named `section-<name>.xml` with an `id` attribute and **no** `formEncounterType` (example: `section-anc-intake.xml`);
  - an `encounterTypes["<uuid>"]` entry in `encounterTypeConfig.js` whose `sections: [...]` list names section objects (`type: "encounter-section"`, `id`, `label`, `icon`, `templateModelUrl`, `editUrl`, each pointing to `getFormResource("section-<name>.xml")`).
  - **Buttons:** every section except the last has **Next**, **Save** and **Cancel** (`<button id="next">`, `<button id="submit">`, `<button id="cancel">`, wired by `setUpNextAndSubmitButtons()` from `scripts/global/nextAndSubmitButtons.js`). The **last** section has only **Save** and **Cancel**, because there is nothing after it (see `section-plan.xml`, `section-ncd-plan.xml`). When you copy a middle section to make the last one, delete its Next button.

### 4. Write the plan, get it approved, and record it on the ticket
- List every file to be touched (see "Where the pieces live"), each section's items as they appear on the paper form, and every open decision:
  - which patients (sex/age filters on the visit action);
  - which location tag (list the locations that already carry it, from the site's `locationtagmaps/*.csv`);
  - which privilege;
  - answer options the paper form leaves unclear.
- Where the paper form and the mockup differ, ask which one wins.
- Get approval before changing any file, then add the agreed plan as a comment on the Jira ticket.
- Concepts: search CIEL first and review the item → concept table. Never create PIH concepts without approval.

### 5. Map each form item to a concept (read-only first)
For each item on the paper form, look for a concept in this order:
1. **Already used by a similar form on the site.** `grep -o 'conceptId="[^"]*"'` in the closest existing forms. For example, the surgical post-op note already uses `PIH:Pre-operative antibiotic administered` and `PIH:12555` (Estimated blood loss, mL).
2. **Already on the server.** Search the site's `documentation/full concept mappings_<date>.csv` by name or by `CIEL,"<id>"`. This shows what the server has, which can differ from OCL. For example, PIH:14739 is mapped to CIEL:161930 "Pre-operative antibiotics given", but its PIH name is "Endocarditis prevention therapy". Check names, not just codes.
3. **In CIEL.** Use the OCL API (`/orgs/CIEL/sources/CIEL/concepts/?q=<term>&verbose=true`). Try several phrasings, then browse neighbouring CIEL ids around a good hit, because related concepts are often created together. Check the class, datatype, units and answers (`includeMappings=true`, `Q-AND-A` mappings).
4. **Nothing found:** propose a new PIH concept. Don't create it until it's approved.

Write the result as a table (item → concept, source, status: on server / clone from CIEL / new PIH) and get it reviewed before any OCL write. Post the table on the Jira ticket as a comment, with a **Decision / notes** column. Every row starts as "Pending" unless it is already decided, and the column is filled in as reviewers decide.

Watch for:
- "Anticipated" vs "actual" values, e.g. anticipated vs estimated blood loss. They are different concepts.
- Findings (class Finding, datatype N/A) are answers, not questions.

_(further steps added as the training session continues)_

### 6. Wire the form into the EMR
Use one feature branch per repo with the same name (e.g. `SL-1498-surgical-safety-checklist` in `sl`, `pihemr` and `pihcore`).

**Where messages go:** add every new message code to `pihemr` (`content/configuration/backend_configuration/messageproperties/messages_en.properties`). That includes encounter type names, visit action labels and section labels. Put a code in a site's `messages-<site>_*.properties` only when the site needs different text for a code that pihemr already defines.

**Encounter type** (`sl` + `pihcore` + `pihemr`):
- `content/content.properties`: `var.encounterType.<name>.uuid=<new uuid>`.
- `encountertypes/<site>EncounterTypes.csv`: `${encounterType.<name>.uuid},,<Name>,<Description>`. Avoid commas in the description, and check whether the file ends with a newline before appending.
- `pihemr` `messages_en.properties`: `ui.i18n.EncounterType.name.<uuid>=<Name>`, at the end of the `ui.i18n.EncounterType.name` block. The parent form's `<h2>` uses this code.
- `pihcore/.../<Site>ConfigConstants.java`: `ENCOUNTERTYPE_<NAME>_UUID`.

**Provider list** (`sl`): if the form needs provider roles that no existing `providerGroup.*` has, add a new `var.providerGroup.<form>` in `content.properties` and use it in `encounterProviderAndRole providerRoles="${providerGroup.<form>}"`. Provider role UUIDs are in `pihemr/content/content.properties` (`var.providerRole.*`).

**Visit page** (`pihemr` `scripts/visit/encounterTypeConfig.js`):
- One `var <x> = { type: "encounter-section", id: "<section form id>", label: "<message code>", icon, shortTemplate: "templates/sections/defaultSectionShort.page", longTemplate: "templates/sections/viewSectionWithHtmlFormLong.page", templateModelUrl, editUrl }` per section. Copy the URLs from an existing section.
- `encounterTypes["<uuid>"] = { DEFAULT: { defaultState: "short", shortTemplate/longTemplate: "templates/encounters/defaultEncounterShort.page", icon, editUrl: hfeStandardEditUrl, showOnVisitList: true, sections: [ ... ] } }`.
- Check the syntax: `node -e "new Function(require('fs').readFileSync('<file>','utf8'))"`.

**Visit action** (`pihcore` + `pihemr`):
- `CustomAppLoaderConstants`: add an `Extensions.<X>_ACTION` constant and put it in `VISIT_ACTIONS_ORDER`. Add it to `PREGNANCY_VISIT_ACTIONS_ORDER` / `MCH_VISIT_ACTIONS_ORDER` only if the form should appear on those dashboards.
- `CustomAppLoaderFactory`: `extensions.add(visitAction(id, "pih.task.<x>", icon, "link", enterStandardHtmlFormLink(PihCoreUtil.getFormResource("<parent>.xml")), <privilege>, <require expression>))`, inside the component's `enable...()` method. Add `cloneAsPregnancyVisitAction(...)` only for the pregnancy dashboard.
- `pihemr` `messages_en.properties`: `pih.task.<x>=<label>` plus the section label codes.
- Check: `mvn -o compile -pl api`, and run `CustomAppLoaderTest` / `CustomAppLoaderComponentTest`.

### 7. Deploy to a local SDK server and check the layout
You can check the layout while the form is still a stub. Only the obs whose concepts exist will save. SDK servers live in `~/openmrs/<serverId>`; look in `openmrs-server.properties` for its `pih.config` and ports. Use a server whose `pih.config` has the locations the form is shown at (e.g. KGH for MCOE).

1. **Build pihemr** (if you changed it): in `pihemr`, `mvn clean install -DskipTests`. This installs `pihemr-content` into `~/.m2`. Don't use `-o` (offline) the first time: the distro module may need dependencies it hasn't downloaded yet.
   - Check: `unzip -p ~/.m2/repository/org/pih/openmrs/pihemr-content/<version>/pihemr-content-<version>.zip '*messages_en.properties' | grep <new code>`.
2. **Build pihcore** (if you changed it): in `pihcore`, `mvn clean install -DskipTests`. The module is `omod/target/pihcore-<version>.omod`.
3. **Build the site distro**: in the site repo (e.g. `sl`), run a full `mvn clean install -DskipTests`.
   - Check that the site's `distro/pom.xml` `parentContentVersion` matches the pihemr version you just installed.
   - Check: `grep pihemr-content= distro/target/classes/openmrs-distro.properties` shows that version.
   - Site repos have no `install.sh`. `openmrs-sdk update-config <serverId>` (from `openmrs-contrib-distro-tools`) builds only `-pl content` when `distro/target` already exists, so it can reuse a stale `openmrs-distro.properties` that points to an older pihemr. The full build avoids that.
4. **Stop the server**, and any other SDK server using the same debug port (default 1044) or Tomcat port.
5. **Deploy the config**: in the site repo, `mvn openmrs-sdk:deploy -Ddistro=distro/target/classes/openmrs-distro.properties -DserverId=<serverId> -DconfigOnly=true -B`.
6. **Deploy pihcore** (if you changed it): copy the `.omod` into `~/openmrs/<serverId>/modules/`, replacing the old one.
7. **Check the files landed** in `~/openmrs/<serverId>/configuration`: the form XMLs in `pih/htmlforms/`, the encounter type in `encountertypes/<site>EncounterTypes.csv`, the codes in `messageproperties/messages_en.properties`, the sections in `pih/scripts/visit/encounterTypeConfig.js`.
8. **Start the server**: `openmrs-sdk run <serverId>` (or `mvn openmrs-sdk:run -DserverId=<serverId>`). Initializer loads the new encounter type at startup. The server is ready when the log shows `Starting ProtocolHandler ["http-nio-<port>"]` (and `PIH Core Module Started` earlier). If you watch the log from a script, match those lines, plus `cannot be started because` for failures. Tomcat here doesn't print `Server startup in`.
9. **Check in the browser**: log in with a user who has the visit action's privilege, pick a location with the right tag (e.g. MCOE Pre-Op), open a patient with an active visit, and check:
   - the visit action shows, and opens the parent form;
   - each section's labels and layout, and any show/hide toggles;
   - saving one section, then viewing and editing it from the visit page, without changing the other sections.

If only the form XML changes after this, you can redeploy the config without restarting: HTML forms are reloaded. Encounter types, messages and pihcore changes need a restart.

If the server was last fully updated a while ago, a new pihcore snapshot may not start against its older modules. The log shows `Module PIH Core Module cannot be started because it requires the following module(s): ...`. Then run a full `openmrs-sdk update <serverId>` (from the site repo, server stopped) instead of step 5, and repeat step 6 afterwards so your local pihcore replaces the one it installs. It lists every change and asks `Would you like to apply those changes to '<serverId>'? [Y/n]`. If that prompt can't be answered (e.g. from a script), the deploy fails with `EndOfFileException`; run the deploy goal from step 5 without `-DconfigOnly=true` and answer `Y`. The newer modules run database migrations at the next startup, so back up the database first if you need to keep it.

### Don't forget: reporting and tests
- **Reporting:** look for a linked reporting / data warehouse ticket (`issue in linkedIssues("<form ticket>")`, or a text search for the form name). If there isn't one, ask whether to create it. Either way, put it in the plan as a step after the form is final. Data-model choices such as obs groups and hidden obs affect how the ETL has to read the data.
- **E2E tests:** add a step for Playwright specs (see `hfe-e2e-specs.skill.md`) once the form is final.

## Common field patterns

**Coded question shown as a single checkbox (answer stored, but "Yes" not shown).** The `answerCode` message replaces the answer's label, so the user sees only the question text:
```xml
<obs conceptId="<question concept>"
     answerConceptId="CIEL:1065"
     answerCode="Antibiotic given in the last 60 minutes"/>
```
A ticked box saves the question with answer Yes; an unticked box saves nothing. `answerCode` is passed through the message translator. SL forms usually put the plain English text there, which is shown as-is when no message property matches. (`answerLabel` takes literal text and skips translation.) Existing examples: the cryotherapy consent in the SL forms (`conceptId="CIEL:1710"`), and SL-1498's `section-before-skin-incision.xml`.

**Repeated questions in one encounter (e.g. counts taken pre-op and post-op).** Create one **ConvSet** concept whose members are the repeated questions plus a **coded "when" question** (e.g. pre-op / post-op). Each section records the set as its own `obsgroup` and puts the "when" answer in through the obsgroup's hidden-obs attributes, so the groups can be told apart:
```xml
<obsgroup groupingConceptId="<count ConvSet>"
          hiddenConceptId="<timing question>" hiddenAnswerConceptId="<pre-op answer>">  <!-- post-op answer in the other section -->
    <obs conceptId="<instrument count>"/>
    ...
</obsgroup>
```
- Use **`hiddenAnswerConceptId`** for a coded answer. **`hiddenAnswer`** is only for text or numeric hidden obs: it was added later (HTML-850), and `laborDeliverySummary.xml` uses it for birth order.
- Check attribute names in `htmlformentry/api/.../handler/*TagHandler.java` (`attributeDescriptors`), and check against `origin/master`: a local checkout may be out of date.

## Stubbing a form before its concepts exist
Concept approval can take a while. You can still build the form's layout first:
- Write every section, label and fieldset as it will finally look.
- Put live `<obs>` tags only where the concept already exists (on the server or in the current OCL export).
- For every other item, keep the label and **comment out** the `<obs>` with `conceptId="PIH:TBD"`, tagged with the ticket and row number from the concept table, e.g. `<!-- SL-1498 #7: new PIH concept pending approval ... -->`. `grep -n 'SL-1498 #'` then lists the remaining work.
- Comment out an `obsgroup`'s start and end tags separately, so the labels inside still show.
- XML comments can't contain `--`.
- Check each file parses: `python3 -I -c "import sys,xml.dom.minidom as m; m.parse(sys.argv[1])" <file>`.
- Keep the stubs on a feature branch (e.g. `SL-1498-surgical-safety-checklist`), and record "Stubbed" / "Live in stub" in the ticket's Decision / notes column.

**Findings vs questions.** CIEL often has a *finding* (e.g. "At risk for aspiration") where the paper form asks a Yes/No question. The SL-1498 decision was to create a new Yes/No question in PIH (closer to the paper form) rather than clone the finding.

## Dictionary issues found along the way
Don't fix unrelated dictionary problems inside a form ticket. Raise a separate ticket (UHM project, current MI sprint) and reference it from the form ticket. Example: UHM-9716 (PIH:14739 name doesn't match its CIEL mapping).

## Gotchas
- The workspace CLAUDE.md says the Custom App Loader Factory is in the `mirebalais` module; it is actually in `pihcore/api/.../apploader/`.
- Images pasted inline into a Jira description are not attachments, so AI tools (and the Jira API) can't read them. Look at every image in the ticket yourself, or get it as a file, before making naming or layout decisions. Don't let an assistant fill in what an image shows.
- In a multi-section form, all sections save into **one encounter**. If two sections use the same question concept (e.g. instrument counts at Time out and again at Sign out), HFE can't tell the two obs apart when editing. Each section's tag matches the first obs with that concept, which may belong to the other section. See "Repeated questions in one encounter" under Common field patterns. _(Not yet confirmed on a server.)_
- "Who can use the form" is controlled in two places, and both need checking:
  1. **Seeing the visit action:** a *privilege* on the visit action in the CALF, held through the user's *application role* (`roles/*.csv`, and user accounts on the server). In SL config, only `Application Role: physician` (and sysAdmin) has `Task: emr.enterSurgicalNote` or the MCH privilege.
  2. **Being selectable as the provider:** the `providerRoles` list on `encounterProviderAndRole` (provider roles such as Nurse (RN), Nurse Midwife, Anaesthetist; the `providerGroup.*` vars in the site's `content.properties`). SL's `providerGroup.group1` has no Anaesthetist or Surgeon.
- Which application roles real staff log in with lives in the server database, not in config. That is employee data, so ask someone who manages user accounts rather than querying it.
- In this workspace, new files are staged in git automatically when they are created (`git status` shows `A`), so `git diff` compares against that staged copy. Use `git diff HEAD` to see everything since the last commit.
- Stopping an SDK server with `pkill -f <serverId>` or `kill $(pgrep -f <serverId>)` from a script can also kill the shell running it, because that shell's command line contains the same text. List the processes first (`pgrep -af <serverId>`), then `kill` the server's Java PID by number.
- Section forms are not registered anywhere except `encounterTypeConfig.js`. If a section is missing from the visit page, check its `sections` list first.

## Worked example: SL-1498 Surgical Safety Checklist (Sierra Leone, MCOE)
- **Ticket:** SL-1498 (epic SL-498 "MCOE Forms"; related SL-1449 Surgical & Anaesthetic forms).
- **Requirement:** one encounter per surgery, filled in by one person in three stages: Sign in (before induction), Time out (before skin incision), Sign out (before the patient leaves). Available at the **MCOE Pre-Op** ward.
- **Decision:** multi-section form, so each stage can be saved and edited separately. Three sections: names, labels and icons are taken from the design image in the ticket:

  | Section label | Phase subtitle | Icon | File / section id |
  |---|---|---|---|
  | Before Induction | Sign in | `fas fa-syringe` | `section-before-induction.xml` |
  | Before Skin Incision | Time out | `fas fa-cut` | `section-before-skin-incision.xml` |
  | Before Patient Leaves | Sign out | `fas fa-door-open` | `section-before-patient-leaves.xml` |

  Parent form: `surgicalSafetyChecklist.xml`, titled "Surgical Safety Checklist", icon `fas fa-clipboard-check`.
- **Decisions:**
  - all patients;
  - existing **Surgery Note Location** tag (KGH: Labour and Delivery, MCOE PACU, MCOE Pre-Op, Staff Ward);
  - privilege Task: emr.enterSurgicalNote;
  - the paper form wins over the mockup;
  - "Antibiotic given in the last 60 minutes" is a single checkbox (see Common field patterns).

  Plan posted as a comment on SL-1498 (2026-12-16). The concept mapping review (31 items, with a Decision / notes column) was posted as a second comment the same day and updated with these review decisions:
  - Repeated counts and equipment items: ConvSet + coded pre-op/post-op question.
  - Rows 9 and 10: new Yes/No PIH questions, not yet created.
  - PIH:14739 issue: moved to UHM-9716.
  - New PIH concepts: not yet approved.
- **Pre-op / post-op answers:** CIEL has none. PIH has 21729 "Inpatient pre-operative" and 21730 "Inpatient post-operative" (Misc, in OCL export 1.8.86). **Decided:** they are the answers for the surgical count group's hidden timing obs. PIH:21435 / 21434 "MCOE Pre-op / Post-op" look like ward names.
- **Stubs:** on branch `SL-1498-surgical-safety-checklist` in `sl`:
  - parent `surgicalSafetyChecklist.xml` (encounter type UUID `f97d386f-ef9d-469f-a451-c8a7604c7bd9`, not yet created);
  - `section-before-induction.xml`, `section-before-skin-incision.xml`, `section-before-patient-leaves.xml`.
  - Live obs: CIEL:1440, PIH:7816 (checkbox), CIEL:165264. Everything else is commented out.
- **Access decisions:**
  - Nurses, anaesthetists and midwives must see the visit and its actions, as well as physicians. Visit-action privilege: `Task: emr.enterSurgicalNote` through **Application Role: physician**, with no role changes; those staff log in with that application role.
  - Provider list: SL `providerGroup.group1` + Anaesthetist + Surgeon.
  - No visit action on the pregnancy dashboard (no `cloneAsPregnancyVisitAction`).
  - No phase subtitles on the sections.
- **Reporting:** SL-1541 (sl-etl table `surgical_safety_checklist_encounter`) already existed, linked as depending on SL-1498, and was added to the plan. Its ETL has to use the hidden timing obs to split the pre-op and post-op counts.
- **E2E tests:** to be added to the plan later.
- The full plan is kept up to date in the first SL-1498 comment ("Implementation plan").
- **Closest examples:** `ancIntake.xml` + `section-anc-intake.xml` (multi-section pattern); `pacuFollowup.xml` (MCOE surgical form, launch rules).
- **Concepts:** apart from fetal heart rate (CIEL:1440) and estimated blood loss, the checklist items are not yet in the SL concept mappings, so they must be found in CIEL or created in OCL.
