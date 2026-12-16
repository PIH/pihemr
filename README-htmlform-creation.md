# Creating an HTML Form

A tool-agnostic, human-readable guide to creating an HTML form (htmlformentry) in the PIH EMR.
Written so the process can be repeated by a developer or any AI assistant.

## Reference docs
- [README-htmlforms.md](README-htmlforms.md) — catalog of the shared forms in this repo
- [content/configuration/backend_configuration/pih/htmlforms/documentation/README.md](content/configuration/backend_configuration/pih/htmlforms/documentation/README.md) — tooling for per-form documentation CSVs and Playwright E2E specs (`hfe-csv-docs.skill.md`, `hfe-e2e-specs.skill.md`, `inventory.py`)
- OpenMRS wiki, HTML Form Entry:
  - [HTML Form Entry Module Reference](https://openmrs.atlassian.net/wiki/spaces/docs/pages/25476979/HTML+Form+Entry+Module+Reference): the tags and their attributes
  - [HTML Form Entry JavaScript Reference](https://openmrs.atlassian.net/wiki/spaces/docs/pages/25475282/HTML+Form+Entry+JavaScript+Reference)
  - [HTML Form Entry Module Getting Started](https://openmrs.atlassian.net/wiki/spaces/docs/pages/25477699/HTML+Form+Entry+Module+Getting+Started)
- [HTML Form Entry UI Module](https://openmrs.atlassian.net/wiki/spaces/docs/pages/25473688/HTML+Form+Entry+UI+Module) (`openmrs-module-htmlformentryui`): the pages PIH EMR uses to enter, view and edit forms (`enterHtmlFormWithStandardUi`, `editHtmlFormWithStandardUi`, `viewEncounterWithHtmlForm`), which visit actions and `encounterTypeConfig.js` link to
- `openmrs-module-initializer` readme/htmlforms.md — how Initializer loads forms from config
- `openmrs-module-htmlformentry` source — the final word on what a tag does (`api/.../handler/*TagHandler.java`). If the wiki is missing or wrong about something you find in the code, update the wiki.

## Where the pieces live

A new form usually touches several repos: the shared config (`PIH/pihemr`), the site's config (e.g. `PIH/pihsl-emr`) and the core module (`PIH/openmrs-module-pihcore`). Paths below start with `pihemr/`, `<site>/` and `pihcore/`, meaning your local checkouts of those repos, wherever they are.

| Piece | Where |
|---|---|
| Form XML | `<site>/content/configuration/backend_configuration/pih/htmlforms/` (site-specific) or `pihemr/content/configuration/backend_configuration/pih/htmlforms/` (shared) |
| Shared subforms (header, provider/location/date) | `pihemr/content/configuration/backend_configuration/pih/subforms/` |
| Encounter type | site `content/content.properties` (`var.encounterType.<name>.uuid=...`) and site `content/configuration/backend_configuration/encountertypes/*.csv`; a Java constant in `pihcore/api/src/main/java/org/openmrs/module/pihcore/<Site>ConfigConstants.java` if Java code refers to it |
| How the encounter shows on the visit page (view/edit, sections) | `pihemr/content/configuration/backend_configuration/pih/scripts/visit/encounterTypeConfig.js` |
| How the form is launched (visit action, location tag, privilege) | `pihcore/api/src/main/java/org/openmrs/module/pihcore/apploader/CustomAppLoaderFactory.java` + `CustomAppLoaderConstants.java` (the "CALF"). `ConfigAppLoaderFactory` in the same package loads apps and extensions from JSON files in the config's `appframework/` folder (`*app.json`, `*extension.json`, `*AppTemplates.json`), and may be an option for new visit actions now or in future |
| Visit action label and other messages | `pihemr/content/configuration/backend_configuration/messageproperties/messages_<locale>.properties` (`pih.task.<name>`), for each supported locale (`en`, `es`, `fr`, `ht`) the sites using the form need |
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
- **Single form:** one XML, one encounter, edited as a whole. Example: `pacuFollowup.xml` in `pihsl-emr`.
- **Multi-section form:** use this when parts are filled in at different times and each part should be saved and edited on its own. It is made of:
  - a **parent form** that only records provider/location/date, built on `pih/subforms/encounter-with-sections.xml` (example: `ancIntake.xml` in `pihsl-emr`);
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

### 6. Wire the form into the EMR
Work on a branch named after the ticket (e.g. `SL-1498`), with the same name in each repo you change: your local checkouts of `pihemr`, the site repo (e.g. `pihsl-emr`) and `openmrs-module-pihcore`. Add more to the name only if the same ticket needs several PRs open at once.

**Where messages go:** add every new message code to `pihemr` (`content/configuration/backend_configuration/messageproperties/messages_<locale>.properties`, each locale the sites need). That includes encounter type names, visit action labels and section labels, so another site can reuse the form without moving them; many site encounter type names are already there. Put a code in a site's `messages-<site>_*.properties` only when the site needs different text for a code that pihemr already defines.

**Encounter type** (site repo + `pihcore` + `pihemr`):
- `content/content.properties`: `var.encounterType.<name>.uuid=<new uuid>`.
- `encountertypes/<site>EncounterTypes.csv`: `${encounterType.<name>.uuid},,<Name>,<Description>`. Avoid commas in the description, and check whether the file ends with a newline before appending.
- `pihemr` `messages_en.properties`: `ui.i18n.EncounterType.name.<uuid>=<Name>`, at the end of the `ui.i18n.EncounterType.name` block. The parent form's `<h2>` uses this code.
- `pihcore/.../<Site>ConfigConstants.java`: `ENCOUNTERTYPE_<NAME>_UUID`.

**Provider list** (site repo): if the form needs provider roles that no existing `providerGroup.*` has, add a new `var.providerGroup.<form>` in `content.properties` and use it in `encounterProviderAndRole providerRoles="${providerGroup.<form>}"`. Provider role UUIDs are in `pihemr/content/content.properties` (`var.providerRole.*`).

**Visit page** (`pihemr` `scripts/visit/encounterTypeConfig.js`):
- One `var <x> = { type: "encounter-section", id: "<section form id>", label: "<message code>", icon, shortTemplate: "templates/sections/defaultSectionShort.page", longTemplate: "templates/sections/viewSectionWithHtmlFormLong.page", templateModelUrl, editUrl }` per section. Copy the URLs from an existing section.
- `encounterTypes["<uuid>"] = { DEFAULT: { defaultState: "short", shortTemplate/longTemplate: "templates/encounters/defaultEncounterShort.page", icon, editUrl: hfeStandardEditUrl, showOnVisitList: true, sections: [ ... ] } }`.
- Check the syntax: `node -e "new Function(require('fs').readFileSync('<file>','utf8'))"`.

**Visit action** (`pihcore` + `pihemr`):
- `CustomAppLoaderConstants`: add an `Extensions.<X>_ACTION` constant and put it in `VISIT_ACTIONS_ORDER`. Add it to `PREGNANCY_VISIT_ACTIONS_ORDER` / `MCH_VISIT_ACTIONS_ORDER` only if the form should appear on those dashboards.
- `CustomAppLoaderFactory`: `extensions.add(visitAction(id, "pih.task.<x>", icon, "link", enterStandardHtmlFormLink(PihCoreUtil.getFormResource("<parent>.xml")), <privilege>, <require expression>))`, inside the component's `enable...()` method. Add `cloneAsPregnancyVisitAction(...)` only for the pregnancy dashboard.
- `pihemr` `messages_en.properties`: `pih.task.<x>=<label>` plus the section label codes.
- Check: `mvn -o compile -pl api`, and run `CustomAppLoaderTest` / `CustomAppLoaderComponentTest`.

### 7. Deploy to a local instance and check the layout
You can check the layout while the form is still a stub. Only the obs whose concepts exist will save.

Use any local PIH EMR instance whose `pih.config` includes the locations the form is shown at (e.g. KGH for MCOE): an OpenMRS SDK server, or a local Docker instance set up the same way as the site's smoke tests (`.github/workflows/smoke-tests.yml`). For setting one up and updating it, see the site repo's README (e.g. `pihsl-emr`: "Using the OpenMRS SDK" and "Using Docker") and the [openmrs-contrib-distro-tools](https://github.com/PIH/openmrs-contrib-distro-tools) docs. Don't repeat those instructions here.

What's specific to form work:
- **Build your local changes first, in order:** `pihemr` (`mvn clean install`), then `openmrs-module-pihcore` if you changed it, then the site repo. The site picks up your local `pihemr-content` only if its `distro/pom.xml` `parentContentVersion` matches the version you installed.
- **Do a full build of the site repo** (`mvn clean install`, not just `-pl content`), so `distro/target/classes/openmrs-distro.properties` doesn't still point to an older pihemr. Check it with `grep pihemr-content= distro/target/classes/openmrs-distro.properties`.
- **A pihcore change** means the instance needs your built `.omod`, and a pihcore snapshot newer than the instance's other modules may not start (`Module PIH Core Module cannot be started because it requires...`). If that happens, update the whole instance, then put your `.omod` back.
- **Restart or not:** changes to form XML alone are picked up without a restart. Encounter types, messages and pihcore changes need one.

Then check in the browser: log in with a user who has the visit action's privilege, pick a location with the right tag (e.g. MCOE Pre-Op), open a patient with an active visit, and check:
- the visit action shows, and opens the parent form;
- each section's labels and layout, and any show/hide toggles;
- saving one section, then viewing and editing it from the visit page, without changing the other sections.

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
Concept approval can take a while. Two ways to keep going in the meantime:

**Preferred: temporary concepts on a local instance.** Define the proposed concepts in Initializer concept CSVs (the `concepts/` domain) on a local SDK server or a throwaway Docker instance. The form then works end to end, so you can try out the concept definitions while they are proposed and created in OCL. Never commit these CSVs: once the real concepts are in OCL and in the distro's export, switch the form to them and rebuild the instance.

**Fallback: comment out the obs.** Build the layout and leave the data out:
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
- Images pasted inline into a Jira description are not attachments, so AI tools (and the Jira API) can't read them. Look at every image in the ticket yourself, or get it as a file, before making naming or layout decisions. Don't let an assistant fill in what an image shows.
- In a multi-section form, all sections save into **one encounter**. If two sections use the same question concept (e.g. instrument counts at Time out and again at Sign out), HFE can't tell the two obs apart when editing. Each section's tag matches the first obs with that concept, which may belong to the other section. See "Repeated questions in one encounter" under Common field patterns. _(Not yet confirmed on a server.)_
- "Who can use the form" is controlled in two places, and both need checking:
  1. **Seeing the visit action:** a *privilege* on the visit action in the CALF, held through the user's *application role* (`roles/*.csv`, and user accounts on the server). In SL config, only `Application Role: physician` (and sysAdmin) has `Task: emr.enterSurgicalNote` or the MCH privilege.
  2. **Being selectable as the provider:** the `providerRoles` list on `encounterProviderAndRole` (provider roles such as Nurse (RN), Nurse Midwife, Anaesthetist; the `providerGroup.*` vars in the site's `content.properties`). SL's `providerGroup.group1` has no Anaesthetist or Surgeon.
- Which application roles real staff log in with lives in the server database, not in config. That is employee data, so ask someone who manages user accounts rather than querying it.
- Two location tags must stay in step: the one on the visit action in the CALF (`sessionLocationHasTag("...")`), which decides where the form can be opened, and the one on the form's `<encounterLocation tags="...">`, which lists the locations the user can choose. SL-1498 uses `Surgery Note Location` for both. If one changes, change the other, or the form can be opened at a location it won't let you record.
- Section forms are not registered anywhere except `encounterTypeConfig.js`. If a section is missing from the visit page, check its `sections` list first.

## Worked example: SL-1498 Surgical Safety Checklist (Sierra Leone, MCOE)
- **Ticket:** SL-1498 (epic SL-498 "MCOE Forms"; related SL-1449 Surgical & Anaesthetic forms).
- **Requirement:** one encounter per surgery, filled in by one person in three stages: Sign in (before induction), Time out (before skin incision), Sign out (before the patient leaves). Available at the **MCOE Pre-Op** ward.
- **Decision:** multi-section form, so each stage can be saved and edited separately. Three sections: names, labels and icons are taken from the design image in the ticket:

  | Section label | Phase subtitle | Icon | File / section id |
  |---|---|---|---|
  | Before Induction | Sign in | `fas fa-syringe` | `section-before-induction.xml` |
  | Before Skin Incision | Time out | `fas fa-cut` | `section-before-skin-incision.xml` |
  | Before Patient Leaves | Sign out | `fas fa-arrow-circle-right` | `section-before-patient-leaves.xml` |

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
- **Stubs:** on branch `SL-1498-surgical-safety-checklist` in `pihsl-emr`:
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
