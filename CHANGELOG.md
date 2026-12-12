# Changelog

All notable changes to OMRFlow are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).
Versions below 1.0 make no compatibility promises.

Entries below the first release are grouped by the development phase that
produced them, because that is how the work was sequenced and how
[the roadmap](docs/wiki/Development-Roadmap.md) refers to it.

## [Unreleased]

### Fixed

- **Reports: export no longer blocked by "No common candidate list has been
  imported" when one is.** The stage read the list only when the project was
  opened, so a list imported or re-imported on Attendance afterwards was not
  seen. It is now re-read every time the stage refreshes.

- **Results and Attendance no longer freeze on a large cohort.** Filling a
  table of thousands of rows re-measured every column for every cell; columns
  are now sized once per fill (shared `gui/table_fill.bulk_fill`). Search
  waits for a pause in typing (Enter searches at once), and on Results it
  filters the rows already read instead of re-deriving every sheet.
- **Reports:** the common candidate list's heading counts the project's sets
  (it said "no sets defined"), its key column names each set's verified
  revision, and its candidates column shows the list's size.
- **Template:** the sheet opens fitted to the view; a fit made while the
  stage was hidden (which left it at about 5%) is redone when it is shown.
- **Answer Key:** the full-credit help no longer names Set A and Set B.
- **Results: the marked sheet scrolls instead of zooming.** Every wheel event
  zoomed, so a touchpad drag (delivered as wheel events) changed the zoom
  instead of moving the sheet. The wheel / two-finger scroll now scrolls,
  Shift+wheel scrolls sideways, and Ctrl+wheel or a pinch zooms; dragging
  pans as before (F1 lists them).
- **A sheet rejected for a rescan could not be settled when no rescan would
  come.** An expelled candidate's sheet, or one rejected under the wrong
  category, kept the results "incomplete: awaiting rescan" with no way to say
  so. Resolve > Rejected / Rescan now offers **No Rescan Coming…** (exclude it
  with the right reason; for an expulsion, the Student ID) beside *Undo
  Reject*, with a line explaining each way out. Attendance lists such sheets
  under the *Rejected* chip with **Undo Reject**, **Reject / Exclude…** and
  **Expel Candidate…**, and the Results warning links to the Resolve view.
  *Candidate was expelled* now also cancels a sheet of theirs that was
  awaiting a rescan (it is in no attendance entry, so it was missed).
  Both steps (rejection undone, sheet excluded) are kept in the ledger
  (`scan_lifecycle.exclude_rejected_scan`).

### Changed

- **Results: an absent candidate is stamped ABSENT.** The Questions and
  Marked sheet views show "ABSENT" in large theme-red letters instead of an
  empty table and a blank sheet.
- **Reports: the *Validate* button is gone; the readiness panel replaces it.**
  Validate only repeated the right-hand issue list in a dialog, sat beside
  *Select Template...* as if it checked the template alone, and said "no
  outstanding issues" while warnings were listed. The panel now opens with a
  verdict (*Ready for final export*, *only as INCOMPLETE*, *ready once the
  session closes*, or *Not ready*), lists blocking issues first with an
  **Effect** and a **Fix on** column, and a double-click goes to that stage.
- **Results tab rearranged.** The scoring rules, the three scoring buttons,
  the summary and the table sit on the left; the selected candidate - marks,
  questions and marked sheet - has the full height on the right (the sheet
  view is about 65% taller at 1600x950). *Review Sheet…* and *Recalculate
  This Candidate* sit in the detail tabs' corner, and the marked sheet's fit,
  zoom, pan, larger-window and export controls share one row.
- **Results summary shortened.** One line names the session and its state,
  one gives the counts (problem counts only when there are any, in red, and
  a single "every candidate accounted for" when there are none), then any
  warning; the rules read as one line (`Correct +1.00 · Blank 0.00 · …`).

### Added

- **Attendance: Mark Expelled... under the table, and an Expelled count.** The
  expel command was only in the detail panel, below the scan, and was hard to
  find. It is now beside *Previous unresolved*, always in view. With a
  candidate selected it expels that one; with none selected it asks for a
  Student ID, so any candidate on the list can be expelled - also one not
  shown under *Exceptions only*. A red **Expelled** chip beside *Rejected*
  counts expelled candidates (students, not sheets); clicking it lists them.

- **Keyboard:** Ctrl+1 ... Ctrl+9 open the workflow stages, Ctrl+PgUp /
  Ctrl+PgDn step to the previous / next stage, and **F1** (Help > Keyboard
  Shortcuts) lists every shortcut. Stage and arrow tooltips show their keys.
- **One status line.** Transient messages and the reviewer now sit in the
  footer beside the version, project, developer credit, licence and Ready
  indicator; nothing is dropped on a narrow window - the credit and licence
  move to a second line.
- **Empty views explain themselves.** An empty Resolve, Attendance or Results
  table says why (no match for the search, nothing left to resolve, no
  results yet) with a link to the obvious next step; the Scan and Calibrate
  previews say what to add or select.
- **Disabled buttons give the reason** in their tooltip (Scan, Calibrate,
  Reports, the inspector's Apply).
- **Accessibility:** filter and reason drop-downs have accessible names;
  small buttons (Attendance count chips and footer, Borderline, Advanced
  Diagnostics, View All, Answer Key set tiles) are at least 24 px tall; the
  title-bar interface zoom reads **A-** / **A+** (View > Interface Larger /
  Smaller) so it is not mistaken for zooming the sheet.
- **Results: Marked sheet.** A *Marked sheet* tab beside the per-question
  table draws the selected candidate's score on their own straightened sheet:
  alignment markers boxed; right answers ringed green; wrong marks crossed in
  red with the right answer ringed; the answer to a blank question ringed with
  a dashed line; each question's mark (`+1`, `-0.5`, `0`) with a tick or cross
  beside it (orange-edged when corrected on Resolve); and the calculation
  ("N correct x 1 - M wrong x 0.5 = T", plus "Raised to the minimum" when
  clamped) in a white box beside the set code. Expelled candidates' scripts
  are stamped EXPELLED with no calculation. Wheel to zoom;
  *Export Image...* saves PNG or JPEG. The sheet opens fitted to its
  width, with *Fit Width*, *Fit Height*, zoom and pan buttons (no scroll wheel
  needed); double-click it (or *Larger Window*) to pop it out into a large
  window that follows the selection - double-click there to close it.
- **Results: Annotate Scripts...** writes every listed candidate's marked
  sheet to a folder as PNG or JPEG, in the background with progress and
  Cancel (the filter and search narrow what is written).

- **Candidate room.** The attendance import reads a *Room* column (Room,
  Room No., Hall, Venue). When the imported worksheet has none, rooms are read
  from another worksheet of the same file listing Roll No. and Room (for
  example *Candidates*). Schema 18 adds `registered_candidate.room`; lists
  imported earlier show no room until re-imported.
- **Attendance: Student ID box ready at once.** Selecting an *Absent but
  script found*, unknown-ID or unread-ID row opens its scan with the Student
  ID box below it; when one expected-present candidate is clearly the closest
  ID it is offered in the box. Nothing is stored until Apply (or Enter).
- **Attendance: "Candidate was expelled"** beside *Accept As-Is*: after a
  confirmation it cancels every script of the candidate (a sheet rejected for
  a rescan is taken back first) and records the expulsion - also for a
  candidate with no script. Results show EXPELLED.
- **Attendance: Expel Candidate...** cancels the selected script and records
  the expulsion against the row's candidate (asking for the Student ID when it
  was not read); the row then shows *Expelled*. *Reject / Exclude* with the
  expelled reason now records the ID too.
- **Resolve: Rejected / Rescan** also lists excluded sheets (wrong document,
  expelled, ...) with **Restore**. **Review Conflicts** opens it when no
  conflict is open but a sheet awaits its rescan.
- **Attendance: "Changed by operator" filter** - rows with a script whose
  Student ID or set a reviewer corrected, or that a reviewer assigned.
- **Double-click the scan** in the Attendance inspector to enlarge it to the
  height of the panel; double-click again to shrink it.
- **Attendance: Export View...** saves the rows shown (current filter,
  search and sort) as Excel or CSV - for example the unresolved exceptions.
  Cell text is never turned into a formula.
- **Attendance table:** a *Room* column, and every column sorts on a click of
  its heading (again to reverse); numbers sort numerically.
- **Candidate list** setting in *File > Project Configuration*, stored per
  project and recorded in the audit log:
  - *One candidate list per set* - unchanged default.
  - *One common candidate list for all sets* - the Attendance stage takes a
    single list, reconciled against every scanned sheet whatever its set.
    Reports has one row, *ALL-SETS*: one combined result built from that
    workbook, each candidate marked against their own set's key, a **Set**
    column, absentees marked ABSENT and merit ranked across all sets. It
    carries one answer-key sheet and one pair of statistics sheets per set.
  - *Ignore the candidate list* - no attendance or reconciliation. Reports
    has one row, *ALL-SHEETS*, which generates an OMRFlow-built workbook per
    set (Rollwise, meritwise, Summary, Answer Key, statistics, Processing
    Log) listing **every** effective scanned sheet. Unread Roll Nos. are
    listed as `UNREAD-<sheet id>` and duplicate Roll Nos. keep a row each,
    both explained in Remarks. A sheet with no set, no verified key or
    answers still under review is listed without a mark, with the reason.
    Sheets with no set read go into a separate *SetUnknown* workbook. XLSX
    only: PDF needs a result template. *Calculate Results* on the Results
    stage writes these workbooks too and opens the exports folder.
- **Combined merit list** (*ALL-SETS-MERIT* on Reports): every set in one
  workbook with a Set column and a single merit list across all sets. With
  the candidate list ignored it lists every scanned sheet; with one list per
  set (two or more sets) it lists every candidate of every set's list, with
  their stored mark, ABSENT or EXPELLED.
- **Expel a candidate**: the Reject dialog on Resolve (and Reject / Exclude
  on Attendance) offers *Candidate expelled / script cancelled*. The sheet is
  excluded with no rescan expected, and results show EXPELLED instead of
  ABSENT. An unread Student ID must be typed.
- **Accept All as Read** on the Resolve stage: an operator override that
  resolves every open conflict of the scan session with its machine reading,
  confirmed and recorded against the reviewer (each can be reopened), so the
  session can close and results run.
- **Reconcile automatically and score**: Calculate Results on a candidate
  list not yet reconciled against the session offers to reconcile it now
  (audited); unresolved exceptions leave those candidates unscored, with
  the reason.

## [0.1.1-alpha.3] - 2026-12-09

### Added

- **File > Set Reviewer...** (Ctrl+Shift+R) and a reviewer indicator in the
  status bar (click it to change). The reviewer's **name, email and phone are
  all required**. The application asks for them at start-up when any is
  missing, and otherwise asks the person at the machine to confirm the saved
  details at every start-up. Kept per Windows user. The audit log still
  records the name; email and phone go into the operator report and the
  evidence package manifest. The Settings dialog shows the reviewer with a
  *Change...* button.
- **Stop** for *Run All Tests* in Calibrate: the run stops after the scan in
  progress and keeps the results so far. The run shows its progress
  (*k / n*).
- Template Designer **Background**: replace the reference image while
  editing, keeping every zone. When the template's four corner markers are
  placed and the new scan's markers are found, the scan is aligned to them,
  so the zones sit over the same printing; otherwise it is resized to the
  page size, with a note when its proportions differ.
- Template Designer **Straighten**: level a reference scan fed at a slight
  angle. *Auto* measures the tilt from the corner markers; the angle can be
  fine-tuned by hand (+-10 degrees, 0.05 steps) with a live preview. The
  corner markers are detected again on the levelled image.
- Both write a **new** image beside the template (the original scan is never
  modified), and undo/redo brings the previous image back. A template not
  yet saved keeps the image in a temporary folder until it is saved, then
  copies it beside the template.
- Resolve, **Original scan** tab: **Show markers** (now bold, and renamed
  from *Markers*) draws the four corner markers and the orientation mark as
  detected, and the template's bubbles projected through those markers; the
  note under the scan says which way up the sheet was read.
- Resolve: **Adjust alignment...** (was *Fix alignment...*) works on any
  sheet. On a registered sheet it starts from the detected markers and top
  edge; moving a marker or changing the top edge redraws the projected
  bubbles live. Approving re-reads the sheet exactly with those markers (no
  print re-registration on top), flags it manually aligned and records the
  approval in the audit log.
- Resolve **Borderline...**: lists answers, Student ID and set-code
  positions decided close to a threshold (adjustable margin, 0.03 fill
  ratio by default) and sheets whose print offset was just below the
  re-registration point (0.10-0.15 pitch by default). Finding queues
  nothing; ticked items are added as *Borderline (requested)* /
  *Borderline print offset (requested)* and resolved like any other
  conflict, a corrected answer reaching export and marking. The audit log
  records who added each one.

### Changed

- Calibrate no longer freezes on a large sample. Rows of the sample table are
  written as each scan finishes and the summary is refreshed at most every
  0.3 s, instead of rebuilding everything after every scan. Adding more than
  100 scans to a sample asks first (*Add all* or *Add the first 100*),
  because each tested scan is kept in memory - a run over thousands could
  exhaust it.

- **Sheets whose form was printed off its corner markers are now read from
  the printing itself** (recognition engine `1.1`). On some sheets the
  coloured form sits up to about 0.4 of a bubble spacing off the black corner
  markers, probably a print-registration fault at the press; zones placed by
  the markers alone then read every bubble off-centre. Each sheet's offset is
  already measured by the scan-quality check; when it is above 0.15 of a
  bubble spacing the sheet is re-aligned to its printed form and read again,
  and the re-alignment is kept only if it brings the printing closer. On a
  real 6,400-sheet set: 278 sheets re-aligned (median offset 0.03 afterwards),
  clean roll-number reads on them 226 -> 276, scan-quality *unusable* 24 -> 0;
  the other 6,122 sheets read exactly as before, and total processing time
  did not increase. Manually aligned sheets are never re-aligned.
- A batch started with an earlier build cannot be resumed with this one,
  because the recognition engine version changed (the existing compatibility
  check says so); start a new batch or reprocess.

### Fixed

- **Saving a template failed** ("path is on mount 'E:', start on mount 'D:'")
  when its reference scan was on a different drive from the template, e.g.
  the scan on a USB stick and the project on `D:`. The template now records
  that image by its absolute path; on the same drive it stays relative.

## [0.1.1-alpha.2] - 2026-12-05

Alpha prerelease from an end-to-end run of the GUI on 6,400 real scanned
sheets with per-set attendance files: Resolve gains manual alignment of folded
sheets and several conveniences, and the window no longer freezes on large
cohorts. No database migration: projects stay compatible with `0.1.1-alpha.1`.
Every earlier limitation still applies; nothing here has been used in a real
scanning room yet.

### Added

- **Fix alignment** (Resolve, *Original scan* tab) for folded or damaged
  sheets that fail registration: choose which edge is the top of the sheet and
  click the four alignment markers in any order, or **Estimate 4th marker** -
  the visible markers are detected and a missing fourth completed from the
  other three, with a suggested top side. After the operator approves, the
  sheet is re-read with those markers: its answers count, it stays flagged as
  *manually aligned* (an alignment-warning conflict), and the approval is
  recorded in the audit log against the operator. The markers are kept for the
  sheet, so *Reprocess All* and the Scan preview read it the same way.
- **Sort by Student ID** in the Resolve queue (Sort box, or the Student ID
  column header); sheets whose ID was not read sort last.
- Right-click a Resolve queue row: **Copy File Name**, **Copy Full Path**,
  **Show in Explorer**.
- **Markers** and **All marks** overlay toggles in the Resolve and Scan
  previews.
- The Resolve queue says when it lists only its first 500 rows in the current
  order (narrow with Type or search to see the rest).

### Changed

- Large cohorts no longer freeze the window (measured on 6,400 sheets):
  - opening the project: 31 s -> 8 s (stored results are decoded only for the
    sheets each set needs);
  - Add Folder: 7 s -> 0.3 s; registering a batch at Process All:
    6.9 s -> 0.6 s;
  - no garbage-collection pauses during a run;
  - attendance import: about 0.2 s of window time per set instead of 1.5 s,
    and no 5-12 s pause on the first set;
  - stages not on screen (Results, Reports, Resolve, Answer Key) catch up when
    they are opened instead of rebuilding after every import, rejection,
    re-read or finished run.
- Placing scripts for a set is no longer quadratic in the cohort size.

### Fixed

- **"Reconciliation failed: DatabaseError"** when several sheets' roll numbers
  could not be read: their entries collided on the shared partial read. Unread-
  ID entries are keyed by scan, and the log now records the database cause
  (never candidate values).
- Resolve could show one sheet's image (and markers) under another sheet's
  conflict when a sheet finished loading just as the operator moved on.
- In a new project, Resolve stayed empty after the first Process All until the
  project was reopened.
- A Results chart could crash the application (access violation in the
  tooltip) when it was rebuilt under the mouse pointer.

### Known Limitations (`0.1.1-alpha.2`)

- Manual alignment needs printed corner markers: a sheet printed without them
  cannot be aligned and must be rescanned (5 of 6,400 sheets in the test set).
- Manual alignment is tested on real scans by automated GUI runs only; no
  operator has used it in a real exam.
- Process All still pauses the window for about half a second while it
  registers a 6,400-sheet batch.
- Opening a project used in this version with `0.1.1-alpha.1` is not tested.
- All `0.1.1-alpha.1` limitations remain.

## [0.1.1-alpha.1] - 2026-12-02

Alpha prerelease for the next real examination: **exam-day evidence
collection**, so the exam computer's record of the day can be taken to the
development computer. Every limitation of `0.1.1-alpha.0` still applies;
nothing here has been used in a real scanning room yet.

### Added

- **Evidence collection** (*File > Settings > Evidence collection*), off by
  default, with a status-bar indicator while on. Kept in
  `<project>/evidence/`; nothing is sent anywhere; no database migration
  (projects stay compatible with `0.1.1-alpha.0`).
  - Detailed (DEBUG) application and project logs, switchable while running.
  - Recognition diagnostic images in both Process All and session mode: failed
    and review sheets only (default), every sheet, or none.
  - Run telemetry (throughput, CPU, memory, disk) for every scan run.
  - An operator activity log: stages and time spent, commands, dialogs, runs,
    errors and freezes - control names and counts only, never candidate data.
- **Flag Sheet...** in Resolve: a per-sheet note for the development team
  (*verified correct* by hand, machine read wrong, roll/ID wrong, alignment,
  scan quality, other). Changes nothing in the results.
- **Tools > Operator Report...**: a structured end-of-session report (scanner,
  paper problems, time and ease per stage, problems, hand-check counts,
  confidence).
- **Tools > Export Evidence Package...**: one ZIP or folder with a consistent
  database copy (SQLite backup API), the project files, the scans (including
  files batches only referenced, mapped in `scans/scan_map.csv`), application
  logs and freeze reports, the audit ledger as CSV and a generated
  `SUMMARY.md`, each file listed with its SHA-256 in `manifest.json`. The
  package contains candidate data, and says so.

### Changed

- The Settings dialog's sections scroll, so the dialog fits a 1366x768 screen at
  175% scaling.
- An open project's log follows the application's log level (it was fixed at
  INFO).

### Fixed

- The Scan stage's end-of-batch summary log line had nine placeholders and
  eight values, so it was never written (a logging error instead). It now
  includes the worker count.
- Crash-test harness races found by the `0.1.1-alpha.0` release runs (test
  code only): a free-running kill landing after every readable sheet (case 2),
  folder-listing order on ext4 (session recovery GUI test), commit coalescing
  under load (cases 4 and 11), and a journal check-then-use race.

## [0.1.1-alpha.0] - 2026-12-01

Alpha prerelease. The plan was
[`development/releases/0.1.1-alpha.0/ROADMAP.md`](development/releases/0.1.1-alpha.0/ROADMAP.md).
Released on the owner's decision with two §8 gates **waived, not passed**
([decision record](development/releases/0.1.1-alpha.0/RELEASE_DECISION.md)):
the real SMB qualification (gate 3 — network-share intake is **unqualified and
unsupported** in this release) and the person-only release-checklist items
(gate 9 — clean-machine test, accessibility pass and final-installer round trip
not performed). Operator evidence is an owner-reported run of `main` on sample
sheets ("worked okay with minor edits"), with no counts recorded.

### Known Limitations (`0.1.1-alpha.0`)

- Real scanning-room qualification not performed; scan-quality decision
  defaults unvalidated.
- SMB / network-share intake unqualified and unsupported (gate 3 waived).
- No fresh 100,000-sheet run on the session architecture (required before
  Beta).
- The installer is **unsigned** (no certificate yet); SmartScreen warns, and
  antivirus products have flagged earlier installers (AVG reported). See the
  build hardening below.
- Clean-machine test not repeated for this build; power loss untested; F8
  prerelease version ordering open (pre-Beta).

### Added (`0.1.1-alpha.0` release pipeline)

- **Antivirus hardening of the Windows build.** The release workflow compiles
  PyInstaller's bootloader from source (`scripts/release/Install-PyInstallerFromSource.ps1`)
  and fails unless the result differs from the prebuilt bootloader shared by
  every PyInstaller program; the installer carries complete version metadata
  (company, description, copyright, product).
- **Authenticode signing with Jsign** (open source, Apache-2.0;
  `scripts/release/Install-Jsign.ps1` pins 7.6 by SHA-256,
  `scripts/release/Invoke-CodeSigning.ps1`). When the repository secrets
  `OMRFLOW_SIGN_PFX_BASE64` / `OMRFLOW_SIGN_PFX_PASSWORD` exist, the workflow
  signs `OMRFlow.exe`, the setup program and its uninstaller, RFC 3161
  timestamped. Without them the build is unsigned and says so.
- `workflow_dispatch` dry run of the release workflow: every gate, the
  bootloader build, signing (optionally with a throwaway self-signed
  certificate) and the installer, **never publishing**.
- The release-gate evaluator accepts `WAIVED` only with an owner waiver citing
  a committed decision record, and reports the verdict as
  *READY FOR OWNER RELEASE APPROVAL — WITH OWNER WAIVERS*.

### Changed (Reports, 2026-11-29)

- Report file names carry the local date and time; regenerating asks
  Replace / Keep both / Cancel; the status line names each file written; a
  preview opens a draft from `%TEMP%\OMRFlow-previews` instead of adding to
  exports; *Generate PDF* checks for LibreOffice first.
- New workbook sheets: *Question Statistics* and *Mark Distribution*
  (frequency table and native Excel histogram).

### Fixed (Reports, 2026-11-29)

- `RANK.EQ` is stored as `_xlfn.RANK.EQ`; the bare name evaluated to `#NAME?`
  in Excel.

### Changed (`0.1.1` line)

- **Attendance, Results and Reports no longer read "the most recently updated
  batch".** They read the active scan session's newest scan / reprocess batch
  that is not superseded, by creation time (`scan_sessions.downstream_batch_id`),
  so retrying an old batch or reopening the project cannot change what is
  scored (removes the cause of `0.1.0-alpha.2` defect 2).
- **Downstream stages read the whole scan session** (revised phase 4,
  ADR-0007). Duplicate-ID detection, the Resolve queue, Attendance, scoring,
  Results, Reports and final export read one canonical effective sheet set
  covering every batch of the session. A Student ID read in two batches is a
  duplicate. A confirmed rescan in any batch replaces its original, across
  generations. Another session is never mixed in. After *Reprocess All*,
  `downstream_batch_id` returns the session's stable population key rather
  than the reprocess batch.
- **Migration 15 (schema 15): session scope.** A scan session records its
  downstream store (`scan_session.downstream_batch_id`), so combining or
  adding batches can never move or silently orphan its Attendance / Results
  decisions; combining two sessions that both hold decisions is refused unless
  the operator names whose to keep. `generated_report` records its session,
  finality and close. Upgraded sessions keep the state the previous version
  showed.
- **Final Export requires a closed scan session.** Results of an open session
  are labelled provisional (Results, Reports, preview file names and logs);
  closing runs closure checks; the Reports stage offers *Close session and
  generate final export*; a final export becomes stale when the session is
  reopened and only regeneration makes it current.
- **Duplicate Student IDs are re-derived incrementally** after a decision -
  only the touched groups - and may be grouped by (set, identifier), an
  office option off by default.
- **Identical images are never read twice** (session-wide, any name or
  folder): linked to the first and listed as duplicates.
- **Downstream stages select a scan session** (*Switch Scan Session*); Resolve
  gains a diagnostic batch filter; *Export Renamed Copies of Session*.
- **A rescan link between two scan sessions is refused**
  (`scan_lifecycle.confirm_replacement`); combine the sessions first.
- **Project Health** reports malformed rescan lineage and split downstream
  state.
- **Intake sources and the intake ledger** (revised phase 5, roadmap D;
  headless - no operator-facing watched intake yet). Named sources (local or
  UNC folders, optionally recursive, with exclusions; a built-in manual source
  created on first use) are reconciled by listing; a file becomes *ready* only
  when stable over the quiet period, openable (a file another program holds is
  *locked*, not broken), read once and both hashed and fully decoded from that
  read (a truncated image with a valid header fails), and unchanged after the
  read. Multi-page TIFF is refused per file. Path is never identity: new bytes
  at a known path are a new, flagged record. An unreachable source changes no
  file's state. Restart re-observes unstable files and re-verifies ready ones.
  A registration API turns explicit ready files into one finite batch (phase 6
  will call it); identical bytes are linked by phase 4's duplicate rule.
  Watched files are copied into the project and the copy verified before it
  counts; sources are never modified (ADR-0008). *Add Folder -> Process All*
  records into the manual source through the same hash and duplicate path, with
  no new operator step. Stabilisation thresholds are per-source configuration
  (starting values, not validated). See `docs/intake.md`.
- **Migration 16 (schema 16): intake.** `intake_source`,
  `intake_source_attachment`, `intake_file`; `batch_scan.intake_file_id` /
  `registered_at`; `scan_batch.source_id`. Additive; writes no row; existing
  scans are not reinterpreted. A schema-16 project is refused by older builds
  with the existing "created with a newer version" message.
- **Project Health** reports intake-ledger inconsistencies (a registration
  without its scan, mismatched links or hashes, a missing verified copy, a
  duplicate without its original, a malformed hash).
- **Continuous-processing engine** (revised phase 6, roadmap E first part;
  headless - nothing in the GUI starts it yet; ADR-0009). Ready intake files
  become finite, sealed units of one source (up to a unit size, or whatever is
  ready after a trickle timeout; starting values, not validated), processed
  while further files arrive and further units form in the same open scan
  session. Each sheet is claimed (`processing`, now actually written) in the
  database before it reaches a worker, read from the verified project copy by
  a warm worker pool, and counted only once its result and its conflicts have
  committed together; a unit's session-wide duplicate-ID and set-code passes
  run before it is finished. After a kill at any point the same session and
  units resume: interrupted sheets are read again, committed ones never. The
  number of sheets in flight is bounded whatever the backlog. Stop primitives
  (pause intake, pause processing, cancel queued, drain and stop) for phase 7.
  *Add Folder -> Process All* is unchanged. **No schema change** (schema 16).
- **`PRAGMA busy_timeout` is set explicitly** (5 s, the value Python's
  `sqlite3` already applied implicitly) on every connection.
- **Project Health** reports a sheet claimed for processing in a batch that is
  not running, and a watched file registered as more than one scan.
- **Quality decisions, rescan suggestions, persisted controls and session
  closure** (revised phase 7, roadmap E second part; merged as `9169933`;
  headless; ADR-0010).
  - A pure, versioned, fingerprinted scan-quality decision layer maps stored
    evidence to *accept* / *accept with warning* / *rescan required* / *retry
    processing* (a software fault is never a paper fault). The default policy
    is labelled **UNVALIDATED DEFAULT**; each scan session pins the policy it
    first used; each read sheet's decision is stored in its own work-unit
    transaction with the policy fingerprint. *Rescan required* is only ever a
    **suggestion**: a named operator confirms it through the existing
    `reject_scan`, or dismisses it (audited). No new recognition threshold.
  - Rescan suggestions for a scan session match any of its batches and any
    intake source, ranked by set code, arrival after the rejection, and
    recency; confirmation stays the operator's.
  - Intake (per session and per source) and recognition (running / paused /
    stopped) intent is persisted and audited; a restart resumes recognition
    only when the stored intent is running. *Finish current and stop* and
    *Cancel queued work* (named operator) are distinct engine policies.
  - **One processing coordinator per project**: the finite Scan stage and the
    continuous engine take a process-local lease; the second gets a typed
    `CoordinatorBusyError`. A refused *Process All* writes nothing.
  - Cross-sheet duplicate Student IDs reach Resolve within one commit (a
    bounded pass after each commit group); a kill in between is completed by
    recovery from stored results.
  - Held, unreadable and unsupported intake files can be released, retried or
    dismissed by a named operator (audited).
  - A bounded, immutable **session snapshot** (11 statements; partitioning
    counts, three progress lines, *caught up* with source reachability,
    per-source state, a registration-failure rate alarm) and **Finish scan
    session** (final reconciliation, every blocker as a typed code, audited
    close; named, audited reopen).
  - **One closure policy.** Reports' one-step *Close session and generate
    final export* and the Scan stage's *Close scan session* close through
    *Finish scan session* (`gui/session_close.py`), not the older Phase C
    checks - found by pre-merge review and fixed before merge. Held files,
    unanswered suggested rescans, unreachable sources and another coordinator
    now refuse those closes too; outstanding rescans / deferred sheets still
    close only by the named operator's audited acceptance. Reports still checks
    first that the chosen sets can be exported at all.
  - Documentation: OMRFlow keeps SQLite's rollback journal (not WAL); a phase 7
    handoff note and the wiki's project-format page that said otherwise were
    corrected. No journal-mode change.
  - **Migration 17 (schema 17)**: `scan_quality_decision`; the session's pinned
    policy and intent; per-source pause. Additive; tested from a schema-16
    project written by the schema-16 build.
- **Operational GUI for continuous multi-source scanning** (revised phase 8,
  roadmap F; branch `feat/0.1.1-phase8-operational-gui`, not merged; no
  migration - schema stays 17). The GUI renders and drives the phase 7
  services; it decides nothing itself.
  - *Finite mode is unchanged*: a project without a scanner source never shows
    session mode, the session list or a polling thread.
  - *Session mode* on the Scan stage (*Session → Add Scanner Source...*): a
    status line in the snapshot's own words (*caught up* is never *complete*),
    three separate progress lines (recognition may fall; no combined
    percentage), live partition counts, warnings (registration-failure rate as
    an uncalibrated warning, suggested rescans, waiting files, stale exports),
    a folded *Sources* table with per-source state and actions, and grouped
    controls: *Start Continuous Scan*, *Pause/Resume Processing*, *Stop →
    Finish Current and Stop / Cancel Queued Work...*, *Pause/Resume Intake*,
    *Finish Scan Session...* (every blocker grouped, with *Go to ...*
    navigation; only the three acceptable kinds may be accepted, by a named
    operator) and *Reopen Session...*.
  - The engine runs in a `QThread` wrapper; the snapshot is read once a second
    in a worker (one read in flight, at most one owed); the session's sheet
    list is SQL-paged (200 rows) with filters by status, source, batch,
    quality, conflict and rescan state, and search by Student ID or original
    file name - its reads run off the GUI thread.
  - *Resolve while scanning*: queues refresh live from the relayed snapshot
    (reads in a worker, the selection and anything being typed kept),
    source / batch filters, provenance (scanner, batch, original file name,
    arrival), *Suggested rescans* (confirm / dismiss by a named reviewer;
    *UNVALIDATED DEFAULT* policy noted) and *Files awaiting decision* (exactly
    the service's options; *Release* disabled while the session is closed).
    Rescan candidates come from every scanner of the session, ranked, with
    provenance; watched-source sheets are named as they arrived, never by the
    content-addressed copy.
  - Closing the window or the project stops scanning safely (current work
    finishes and is saved) and leaves the session open; the question says so
    and defaults to *Cancel*. Reopening shows the reconstructed state, and
    the persisted pause, before anything starts.
  - Tested by GUI tests over the engine rig (10,000-sheet responsiveness with
    arrivals, 100,000-row paging, a real-kill recovery), native scripted
    screenshots and a scripted local three-folder run with the production
    worker pool. **Not used by an operator; not tested on a network share or
    with a real scanner.**
- **Automated intake qualification harness (`0.1.1` revised phase 9; no
  migration, schema 17).** `python -m omr_scanner.tools.intake_qualification
  --self-test | --release-scale` (package
  `omr_scanner.evaluation.intake_qualification`, documented in
  `docs/intake_qualification.md`): a supervisor plans a deterministic
  multi-set cohort with exact ground truth, renders it with the synthetic
  sheet generator, and drives three separate scanner-writer processes
  (partial writes, the same file names at every source, byte copies within
  and across sources, a source outage by removing a folder junction) against
  a separate OMRFlow coordinator process (continuous engine, real worker
  processes, scripted operator through production services) that it kills
  with `TerminateProcess` at state-chosen points and restarts into the same
  project and session. The 16 release-blocking assertions of
  `ACCEPTANCE_CRITERIA.md` §5.2, crash cases 1–15 and endurance cases A–E are
  evaluated from evidence logged outside the killed process; the verdict
  (`QUALIFIED` / `ALL RUNS PASSED — NOT THE RELEASE QUALIFICATION` /
  `FAILED`) is generated, never typed. An uninterrupted control run, a finite
  Scan-stage control and the golden one-batch regression run in the same
  campaign. The Phase 10 finite harness is unchanged. Synthetic, local-disk,
  source-build only: **not** SMB, real-scanner, power-loss or installed-build
  evidence. The release-scale campaign (3 scanner processes, 10,189 files,
  8 real kills and a clean close, 4 sets) ended **`QUALIFIED`** at
  `542b2af`; compact evidence in
  `docs/release/validation/0.1.1-alpha.0-phase9-intake/`, details in
  `PHASE_I_HANDOFF.md`.
- **Release-gate tooling (`0.1.1` revised phase 10; no migration, schema
  17).** Nothing an operator sees changes.
  - `OMRFlow.exe --intake-qualification-coordinator` (hidden, not in
    `--help`): the packaged executable runs the headless intake-qualification
    coordinator, so the intake campaign's application under test - and what
    its real kills hit - can be the **installed** build
    (`intake_qualification --coordinator-exe`); each incarnation records
    whether it is frozen, where its package lives and its SQLite library and
    connection settings.
  - **SMB qualification** (`python -m omr_scanner.tools.smb_qualification
    prepare | run | rehearse`, `docs/release/SMB_QUALIFICATION.md`): the
    Phase 9 cohort packaged per scanner PC, a PowerShell scanner writer that
    needs no Python (`scripts/smb/Invoke-OmrflowScannerWriter.ps1`), one
    forced restart and a person-made share outage that is observed rather
    than assumed, per-source listing cost and completion-to-ready latency, and
    15 assertions; genuineness is decided from facts (UNC host, the writer's
    own host, a local fixed disk for the database). A rehearsal on local
    folders is never SMB evidence.
  - `tools/release_validation/installed_checks.py` (installed-build upgrade
    and post-kill GUI checks through UI Automation) and
    `tools/release_validation/release_gate.py` (the `ACCEPTANCE_CRITERIA.md`
    §8 verdict computed from a committed matrix).
  - Evidence: `docs/release/validation/0.1.1-alpha.0-installed/`; details in
    `development/releases/0.1.1-alpha.0/PHASE_J_HANDOFF.md`. **Real SMB
    qualification: not performed (no second machine); the release gate is
    not met.**

### Fixed (`0.1.1` line)

- **Documentation:** *Upgrade Compatibility* attributed to the released
  `0.1.0-alpha.2` the refusal message of the schema-12 build `0ed96ed`; the
  actual `v0.1.0-alpha.2` refuses a project `0.1.1` has opened with *"The
  project file is not valid"* (its strict `project.json` reader rejects the
  new `active_template` key), and the database-only pre-migration backup does
  not undo that - copy the project folder (revised phase 10, checked against
  the released code). *Installation* listed the settings file under
  `%LOCALAPPDATA%`; it is under `%APPDATA%`.
- **Release-validation framework:** a relative `--results-dir` handed the
  launched application a relative log directory, so the "a log was written"
  check failed for the packaged and installed launches although the log
  existed (revised phase 10).

- **A scanner source lost in the middle of a reconciliation pass marked its
  files vanished** (found by the revised phase 9 release campaign). When the
  source's folder went away between a pass's listing and its file reads (the
  campaign removes a folder junction; a dropped share can read the same way),
  the files read after it were marked *vanished* and the source *online* for
  that pass; they reappeared on reconnection, so nothing was lost. A read that
  finds a file gone now checks whether the source still lists: if not, the
  source is recorded unreachable and its files are left as they were (and left
  ready by registration). A file deleted from a reachable source still
  vanishes.
- **A watched-source sheet re-read by *Reprocess All* was listed under its
  content-addressed copy name** instead of the name it arrived with (found
  while building the revised phase 9 harness).

- **Resolve showed no sheet image for a live session it anchored itself to**
  (revised phase 8, before merge): no template came with the snapshot, so the
  sheet was never re-read; it now uses the project's template.
- **Test fixtures:** the phase 7 snapshot-scale fixture wrote conflicts of an
  invalid type, so its timings were measured without conflicts; a phase 7
  real-kill test took the restarted child's pid as the largest one (Windows
  pids are not monotonic).

- **A project could not be reopened after a writer was killed mid-commit.**
  The rollback journal left behind is "hot"; the read-only probe that decides
  on a pre-migration backup could not roll it back and its error escaped, so
  `open_project` failed. SQLite's own recovery now runs first (found by revised
  phase 5's real-kill test; present on `main` before).
- **The schema-14 upgrade fixtures' databases were never committed**
  (`.gitignore`), so the migration-15 upgrade tests could not pass on a clean
  checkout.

- **Crash-safe Scan and Resolve persistence (`0.1.1` revised phase 3; no
  migration).** Closes the four required pre-Alpha defects (ADR-0006):
  - *S1* - a sheet's own conflicts were written only when a whole run ended,
    so a crash left every committed sheet without them, for good. A sheet's
    result and its conflicts now commit in one transaction; the batch-wide
    duplicate-ID / set-code / re-import checks complete before a batch leaves
    `running`, and reopening completes them for a batch a crash interrupted.
    Results an earlier build saved without conflicts get them on the next
    writable open, once, from the stored results - no sheet is read again.
  - *S2* - reopening a project now brings the Scan stage back on the
    interrupted batch (same session, same batch, sealed or open), with
    *recognised / failed / pending* counted from the database, before Resume.
  - *S3* - a sheet is counted and marked done only once it is saved; one read
    but not yet saved shows as *saving*, and a store that fails says how many
    were *not saved*.
  - *R1* - Resolve opens on its own after a reopen, with every committed
    decision and exactly the unresolved queue.
  Each sheet is committed alone whenever the database keeps up (measured
  ≈ 12-13 ms per sheet on a local SSD); only a burst may share a commit,
  ≤ 25 sheets / 2 s. Process All on a restored batch reads only what
  is not saved. Recovery never creates a session, batch or supersession. New
  Project Health findings for the states this rules out. Tested with a
  real-process kill matrix (ACCEPTANCE_CRITERIA §5.4 cases 1-15 at 40 sheets,
  the 1/25/50/75/99 % series also at 1,000); **power loss not tested**; not
  used by an operator.
- **Re-syncing a sheet whose conflict had been withdrawn appended a duplicate
  `WITHDRAWN` audit event** each time (an identity comparison on a string).
- **Stop-and-exit mid-run skipped the batch-wide review checks** and marked
  the batch cancelled without them.
- **Closing the window could abort the process at exit** when the Scan stage's
  preview worker was still reading a sheet (no batch running): the window now
  waits for it, as it already did for a running batch.
- **`processing_manifest` is now written** - at every batch seal and at the
  end of every processing run (`0.1.0-alpha.2` defect 6).
- **A lower-case set code could not find its answer key** (latent
  `0.1.0-alpha.2` defect 5): keys were stored as typed and looked up
  upper-cased, and the registry compared exactly. All lookups are now
  canonical.

### Added

- **Scan sessions and finite batches (`0.1.1` revised phase 2; schema 14).**
  `Project → ScanSession → finite ScanBatch` (ADR-0005). The first *Process
  All* creates a scan session silently (named after the exam and the date); a
  later *Process All*, including after reopening the project, adds a new batch
  to the same session instead of starting an unrelated one, and seals the
  previous batch. A sealed batch never gains members; a rescan for one goes
  into a new `rescan` batch of the same session (still confirmed on Resolve
  and counted in the original's batch). *Reprocess All* creates a `reprocess`
  batch that supersedes the original through a first-class, reversible
  `batch_supersession` record; nothing is deleted. Sessions pin their first
  batch's template identity and ask before a different one. A minimal
  *Session* menu on the Scan stage: New, Rename, Close (seals every batch),
  Reopen (final outputs become stale), Combine (explicit, audited, refuses
  duplicate effective sheets and template mismatches). Every transition is an
  audit event. Migration 14 adds `scan_session`, `batch_supersession` and four
  `scan_batch` columns; an upgrade backfill on the first writable open puts
  each existing batch in its own sealed `legacy` session, groups two batches
  only through an unambiguous confirmed cross-batch rescan, and reports
  ambiguous cases. Project Health checks lifecycle integrity. Implemented;
  automated tests passing; not used with a real scanner or by an operator.
  **Session-level aggregation and crash-safe recovery are not part of it**
  (crash-safe recovery: revised phase 3, under *Fixed*).

- **Canonical set identity and printed set marks (`0.1.1` phase A; schema
  13).** Set codes are compared without regard to case, compatibility width
  or surrounding spaces (`unicodedata.normalize("NFKC", code).strip().upper()`)
  in one place, `domain/set_identity.py`, used by every stage; an architecture
  test forbids direct comparisons. Defining `a` beside `A` is now refused
  (reverses the documented exact-match rule). A set may be *Printed on sheet
  as* another mark (Set `10` as `A`): Project Configuration validates the mark
  against the template and against every other set; the effective set after
  Resolve is the logical set while the raw reading is kept; Resolve shows
  *Set 10 (A on sheet)* and accepts the logical code in the set-code editor;
  the Answer Key solution-sheet check compares the read mark with the chosen
  set's mark; the synthetic generator marks the physical value (`10=A` in the
  set list); the scan-results CSV gains a `set` column for mapped projects.
  Migration 13 adds `project_set.canonical_code` (unique where not NULL) and
  `project_set.physical_mark`; a legacy `A` / `a` pair is kept, never merged,
  reported by Project Health and Project Configuration, and blocks only its own
  reconciliation, key verification, scoring and reports until renamed.
  Implemented; automated tests passing; not used with a real scanner or real
  paper. See `development/releases/0.1.1-alpha.0/PHASE_A_HANDOFF.md`.

- **Results Dashboard tab.** The Results stage now has two tabs: *Results*
  (the existing stage, unchanged) and a read-only *Dashboard* with statistics
  for *Overall Exam* or one set: scored-script count, mean, median, mode,
  sample standard deviation, minimum, maximum, quartiles; a marks histogram
  (5-mark bins on a 100-mark paper) with mean and median; box plots; a set
  comparison; per-question % correct with difficulty bands, corrected
  point-biserial discrimination, correct / incorrect / multiple / blank
  shares, easiest and hardest questions, option (distractor) counts with the
  key highlighted, *Questions to review* flags and KR-20 with its standard
  error of measurement. It analyses exactly the rows the Results table lists
  (effective set code and answers, one row per candidate), regenerates each
  question's outcome with the scorer and the key revision that produced the
  mark, computes off the GUI thread and caches by a fingerprint of the
  results. Question statistics are never combined across sets, which have
  their own keys and no recorded question mapping. Charts are drawn with
  `QPainter`; no new dependency. New `services/result_analytics.py`; no
  schema change.

- **Attendance dispositions: Keep This Script, Reject / Exclude, Defer,
  Restore.** A duplicate is settled by inspecting each copy (*Script 1 of N*,
  with file, batch, scan number, recognised and effective ID and set) and
  keeping one; the others are rejected / excluded in one audited transaction.
  An unwanted sheet (wrong form, accidental or blank scan) is rejected /
  excluded with a reason; an undecided one is deferred - kept, counted and
  warned about on Attendance, Results and final export, but not scored.
  *Rejected* and *Deferred* counts and sheet views; Restore and Undo Last
  Disposition. Built on the Reject & Rescan lifecycle (two new states,
  `excluded` and `deferred`; no schema change), so reconciliation, duplicate
  detection, scoring, results and exports share one eligibility rule. New
  reconciliation status *Script deferred - decision postponed*; new readiness
  issue *sheet deferred* (acknowledgeable). Results no longer lists a blocked
  result whose entry no longer exists. *Set Script Aside* is retired for new
  decisions (existing ones are honoured and reversible).
- **Reject & Rescan.** Resolve can reject an unusable scan (*Reject / Rescan…*,
  `R`) with a reason and an optional case identity; it stops contributing to
  reconciliation validity, scoring, results and exports at once, without
  deleting anything, and can be undone until a rescan is confirmed. A
  *Rejected / Rescan* view of the Resolve queue lists cases, suggests rescans
  by effective Student ID (never by file name), links one only on explicit
  confirmation, and compares original and replacement. Exact re-imports of
  rejected bytes are linked back, never resurrected. Final export with an
  outstanding rescan requires an audited *Export incomplete results*
  acknowledgement. *Tools > Purge Rejects* quarantines or deletes superseded
  originals' images, only inside the project's own scan folders. New table
  `scan_rejection` (schema migration 11); lifecycle events in the existing
  audit ledger.
- Attendance distinguishes **Script found — set unresolved** and **Script
  received but rejected — rescan required** from *Missing script*.
- **Reject & Rescan across batches.** Rescan suggestions and *Choose from all
  scans…* (SQL-searched, capped) cover the whole project; a candidate from
  another batch is labelled with it. A confirmed cross-batch replacement stands
  in for its original in the original's batch and is placed *counted
  elsewhere* (`ScriptSetPlacement.COUNTED_ELSEWHERE`) in its own, so it counts
  once; scoring reads its answers from its own batch. No schema change.
- **All processed sheets** view on Resolve: every read sheet of the batch,
  paged and searched in SQL, from which a sheet with no conflict can be
  rejected. It adds nothing to the unresolved counts and is not walked by
  Ctrl+Up / Ctrl+Down.
- Machine review event **`redetected`** (*Detected again*): re-opens a
  duplicate-ID record the machine had withdrawn once both sheets count again.

- **Answer keys and solution sheets in generated datasets.** Every synthetic
  dataset now has `solution/` with, per set, a clean solution OMR sheet
  (`Set_<code>_Solution.png|jpg`, drawn by the ordinary renderer from the real
  template, Student ID blank), the key as text (`Set_<code>_Answer_Key.txt`, the
  answer string `services.answer_key.read_key` and the Answer Key stage already
  accept) and the sheet's ground truth (`Set_<code>_Solution.json`,
  `role = "solution"`). All are derived from one canonical key per set,
  recorded in the manifest as `generator.answer_keys` and
  `generator.solutions`. On by default; **Generate solution sheets and answer
  keys** in the dialog, `--no-solutions`, `generate_dataset(generate_solutions=)`.
  Stale solution files from an earlier run into the same folder are removed.
- **Candidate answers decided against their own set's key.** Each candidate's
  target share of correct answers is drawn from a truncated normal distribution
  (default mean 65 %, SD 15 %, 0–100 %), exactly that many questions take the
  key's answer and the rest a different valid option; the case plan's
  deliberate test conditions are laid over that unchanged. Intended answers and
  targets are recorded per sheet in `metadata.performance`, and the cohort's
  observed distribution in `generator.performance.observed`. **Fully random
  (legacy)** / `--performance-distribution random` reproduces the previous
  answers exactly. `omr_scanner.evaluation.performance`,
  `omr_scanner.evaluation.answer_keys`; generator version **2.3**.

### Fixed

- Undo Reject, and removing a replacement link, left a duplicate-ID record that
  had been withdrawn when its partner was rejected withdrawn; every lifecycle
  change now ends with the canonical duplicate pass for each batch concerned,
  and Resolve, Attendance and scoring agree.
- The field inspector opened from Attendance on a cross-batch replacement read
  its review records from the viewed batch - so it saw none, treated disputed
  positions as confident readings and would have filed the correction there;
  it now uses the scan's own batch.
- *Undo Reject* on an original whose image had been quarantined or purged was
  refused with advice to remove the replacement link first, which is refused
  too. Both refusals now give one explicit reason, and the case panel shows it
  beside the disabled action.

- A scan added to the Scan stage's list after its batch had been registered was
  read but never stored; it is now registered in the batch
  (`batch_store.add_scans_to_batch`).

- **Physical corner folds in generated datasets.** Micro / small / moderate /
  severe folds at any of the four page corners, off by default, in **both**
  rendering modes. The fold is applied to the *composed* sheet — printed
  artwork, registration marks and the candidate's own marks fold together —
  after everything is on the page and before the scanner's blur and noise. It
  is a local deformation, not a global transform: the corner triangle is
  vacated, its mirror image is covered by the flap, and the rest of the page is
  untouched.

  Marker interaction is computed from the template's **actual marker
  geometry** — every registration marker and the orientation mark as polygons,
  with each affected marker recorded individually and with its own overlap
  fraction. There is no "corner marker" or "side marker" concept: a template
  whose mark sits along an edge is handled by the same arithmetic. An
  interaction the geometry cannot produce (two markers under one fold at a
  corner that has only one) is reported as not applicable rather than faked.

  A fold sets `expect_failure` only when a registration marker is ≥ 90 %
  covered, which is a geometric statement; between "touched" and "substantial"
  the dataset deliberately asserts no outcome. Available as **Tools →
  Developer / Testing → Generate Synthetic Test Dataset… → Physical page
  deformation** and as `--folds` with `--fold-frequency`, `--fold-corners`,
  `--fold-severity` and `--fold-max-per-sheet`.
- `omr_scanner.imaging.folds` (`FoldSpec`, `FoldCorner`, `FoldSeverity`,
  `PagePlacement`, `apply_corner_fold`, `fold_region`, `overlap_fraction`) and
  `omr_scanner.evaluation.fold_plans` (`FoldPolicy`, `marker_outlines`,
  `measure_overlaps`, `classify`, `solve_fold`, `plan_folds`,
  `describe_folds`).
- **A second synthetic rendering mode: synthetic marks on a real scanned
  sheet.** `RenderMode.REFERENCE_SCAN` draws only the candidate's ink and lays
  it on a scan of a real blank form, so the paper, printing, illumination and
  scanner behaviour in a generated dataset are real rather than modelled. The
  blank scan is registered once per run through the production
  `imaging.align_sheet` pipeline, not a second registration built for the
  generator; a scan that will not register is refused before any sheet is
  written. Available in **Tools → Developer / Testing → Generate Synthetic Test
  Dataset…** and as `--render-mode reference_scan --reference-scan <file>`.
  The logical ground truth is identical to the template-rendered mode for the
  same seed. See [Synthetic datasets](docs/testing/SYNTHETIC_DATA.md).
- **Colour, grayscale and black-and-white output** for both rendering modes
  (`--color-mode`, and a **Colour** control in the dialog). Colour is chosen
  before degradation so noise and blur act per channel; bilevel quantisation
  happens last, so a one-bit dataset really has lost the grey levels a faint
  pencil mark lives in.
- `imaging.synthetic.render_mark_layer`, `composite_marks`, `distort_image`,
  `page_distortion_homography`, `capture_channels` and `quantise_to_output`;
  `evaluation.reference_scan` (`load_reference_scan`, `render_onto_reference`,
  `ReferenceScanError`); `evaluation.synthetic_dataset.strip_unrenderable_defects`.
- `ConflictType.requires_resolution` and `FieldKind.is_record_identity`
  (`omr_scanner.domain.review`) — the single definition of what belongs in the
  Conflict Resolution queue, read by detection, the store, the GUI and the
  health check instead of each deciding for itself.
- `services.scoring._scorable_answer` — an answer the engine could not reduce
  to one option is marked as a multiple (`?`), never as the option it nearly
  said and never as a blank.

### Changed

- Synthetic generator version is now `2.2`; manifests and per-sheet ground
  truth record `render_mode`, `color_mode`, the reference scan's name and
  registration quality, and - for a folded sheet -
  `metadata.physical_augmentation` with each fold's corner, severity, both
  depths, its crease in normalised page coordinates and every marker it
  covered. `generator.folds` records the fold policy, and is `null` when
  nothing was folded. A dataset rendered onto a real scan records its
  resolution as `null` rather than echoing back a `--dpi` that was not applied.
  In that mode, marker and orientation defects are removed from the case
  *and from its tags and `expect_failure`*, because the printed marks belong to
  the scan — a benchmark therefore never reports a `MARKER_MISSING` category it
  did not test.
- **Conflict Resolution now applies only to the student ID / roll number, the
  set code and sheets that could not be read.** An ambiguous or multiply-marked
  *answer* is no longer a conflict: it stays in the recognition result, exports
  unchanged (`B-D`, `?`, `B?`, blank) and no longer waits for a human. A batch
  with 100 ambiguous answers, 2 disputed student IDs and 1 disputed set code
  now reports **3** unresolved conflicts, not 103 — on the Scan badge, in the
  Resolve summary, in the export's `unresolved_conflicts` column and in the
  project health check. Enforced in `services.conflict_policy`, where conflicts
  are created, rather than filtered in the GUI.
- Ambiguous answers no longer block a batch through the conflict-resolution
  stage, nor block scoring. An unresolved **set code** still does.
- `ConflictPolicy.flag_blank_answers` removed: with answers out of the conflict
  system it decided nothing.
- Resolve stage wording and its conflict-type filter now describe
  identification conflicts only; the Results page's **Review Answers…** button
  is **Review Sheet…**.

### Fixed

- **The Answer Key, Attendance, Results and Reports stages never received the
  project's template** in the running application — only the Scan stage did
  (`MainWindow.broadcast_template` had no caller outside the tests) — so no
  answer key could be entered. The Scan stage now emits `template_changed`
  and the window relays it.
- **Results could not score a project with per-set attendance.** It read only
  the project-wide candidate list, which a project with defined sets does not
  have. It now scores every defined set's active list, then any project-wide
  one (`scoring_store.scoring_rosters`), each against the key of the set read
  from the candidate's own script.
- **Results picked up its candidate list only when a project was opened**; a
  list imported or re-reconciled on the Attendance stage is now seen at once.
- **Read From Solution Sheet… with another set selected** silently kept the
  selected set, so saving filed the key under the wrong set. It now warns,
  naming both sets, and still does not switch the set by itself. Its file
  chooser now opens on the project folder rather than the working directory.
- **The answer-key editor kept the previous project's key** when another
  project was opened; it is cleared on a project change (not when the same
  project is re-announced).
- A project scanned by an earlier build keeps its stored `answer_*` conflicts
  and any decisions recorded against them, but they no longer appear in the
  queue or in any count, and a re-read withdraws the untouched ones. Nothing is
  deleted or rewritten on load.

### Security

---

## [0.1.0-alpha.2] - 2026-09-24

**Alpha: for evaluation and testing.** No change to the maturity claim of
`0.1.0-alpha.1` — real examination-data qualification is still incomplete,
and the 100,000-sheet acceptance run has still not been executed. See
[Known Limitations](docs/wiki/Known-Limitations.md).

This release redesigns the application shell, adds a template-driven
synthetic dataset generator with paired attendance workbooks, and fixes the
cross-platform CI failures that affected the Ubuntu job.

### Added

- **Synthetic test-dataset generator** driven by a real `.omrt` template
  (`omr_scanner.evaluation.synthetic_dataset`). Renders labelled sheets
  across nine case families — baseline, set code, mark styles, geometry,
  markers, paper, student ID, answers, intensity, cropping, image quality
  and duplicates — with the profile's edge cases generated first, so a small
  dataset is a spread of the interesting ones rather than a random sample.
- **Synthetic attendance population and reconciliation ground truth**
  (`omr_scanner.evaluation.attendance_dataset`). Writes one `.xlsx` per
  question-paper set in the layout the Attendance stage imports, plus
  `candidates.csv` and `reconciliation.csv`. Thirteen conflict kinds are
  assigned by quota rather than probability, so a given seed and roster size
  produce a deterministic composition, and every conflict can be guaranteed
  to appear at least once.
- **Collapsible form sections** (`omr_scanner.gui.widgets.collapsible`), used
  by the generator dialog.

### Changed

- **The application shell is one compact row.** The menu, wordmark, workflow
  ribbon, density controls and window buttons now share a single row that is
  also the title bar, replacing the separate header band, the tagline and the
  per-page name banners. The nine-stage ribbon never wraps: it scrolls, and
  then collapses to the current step with a flyout, as the window narrows.
- **The Generate Synthetic Test Dataset dialog fits a laptop screen.** Its
  minimum height was previously taller than the usable height of a 1366×768
  display, so the window could not be resized small enough to reach the
  bottom controls. The form now scrolls inside a fixed footer, sizes itself
  from the available screen geometry, and folds the settings that are changed
  least often.
- README's demo animation regenerated from the redesigned GUI.

### Fixed

- Three defects that failed CI on Ubuntu but not on Windows: an unreachable
  statement flagged by mypy in `process_containment`, workflow-navigator
  label elision, and a forced-kill test that left orphan workers behind.
- The synthetic renderer drew from the case plan rather than the bound
  candidate, so attendance-driven mark changes were recorded in the ground
  truth but never rendered into the image. Metadata-only tests could not see
  this; the regression guards now measure ink.

### Removed

- Two example scans (~12 MB) committed by accident in `2503a27`.

---

## [0.1.0-alpha.1] - 2026-09-22

**The first installable release. Alpha: for evaluation and testing.**

OMRFlow's core workflow is implemented end to end — design a template,
process scanned sheets, resolve what recognition could not decide, reconcile
attendance, score against an answer key and generate result workbooks — and
is covered by an automated suite of just over four thousand tests against
synthetic data.

**Real examination-data qualification is not complete.** No real attendance
workbook and no real scanned cohort has been processed end to end. Treat
every generated result as requiring independent verification. See
[Known Limitations](docs/wiki/Known-Limitations.md).

### Highlights

- A Windows installer, so OMRFlow can be evaluated without a Python
  development environment.
- Template designer for `.omrt` documents: registration markers, bubble
  grids, per-bubble adjustment, validation.
- Geometric normalisation of a scan to the template's canonical page —
  rotation, translation, scale, skew and perspective.
- Configurable multicore batch recognition, with identical results and
  output ordering on any number of cores.
- Durable batches: processing survives being interrupted and resumes.
- Conflict review, with every manual correction recorded append-only beside
  the machine's original reading.
- Candidate and attendance reconciliation, including absent-with-script and
  present-without-script.
- Answer keys verified per examination set; scoring with optional negative
  marking; standard competition ranking.
- Result workbooks built from the examination office's own attendance
  workbook, preserving its formatting and logo, plus a merit-ordered sheet
  with absentees removed.
- Project health checking, backup and restore, and recovery after an
  interrupted run.

### Added

Everything in this release is new; the per-phase detail is recorded in the
sections below, which were written as each phase completed. This release
additionally adds the release infrastructure itself:

- **Centralised versioning.** `src/omr_scanner/_version.py` is the single
  place the version is written down; `pyproject.toml` reads it from there,
  and a test fails if a second copy appears. The release channel (*Alpha*,
  *Beta*, *Release Candidate*, *Stable*) is derived from the version string
  rather than configured beside it, so a build cannot claim a maturity its
  version does not support.
- **Alpha identification.** The About dialog states the version, the release
  channel and the qualification warning, and its version line carries the
  exact build identifier including the source commit. The window title shows
  the version so a screenshot identifies the build.
- **Windows packaging.** A PyInstaller bundle and an Inno Setup installer,
  `OMRFlow-<version>-Setup-x64.exe`, needing no Python on the target
  machine. Per-user install by default; projects, configuration and logs
  live in the user profile and are untouched by installing, upgrading or
  removing OMRFlow.
- **Release scripts** under `scripts/release/`: build, installer, checksums,
  packaged-application smoke test, installer round-trip test and release
  verification.
- **Self-containment verification.** `packaging/audit_dependencies.py` parses
  the PE import tables of every binary in the bundle and reports any DLL that
  would not resolve on a fresh machine, and
  `scripts/release/Test-SelfContained.ps1` installs the release installer and
  launches it with no Python on the `PATH` and every `PYTHON*`/`QT*`
  environment variable cleared. Both are substitutes for the clean-machine
  test, not replacements for it, and say so when they pass.
- **Windows Sandbox scaffolding** in `packaging/sandbox/`, so the
  clean-machine test is one command on a host that has Sandbox enabled. The
  payload it stages is the installer and its checksum only — never the source
  tree, since an importable source tree is one of the defects that test
  exists to catch.
- **SHA-256 checksums** for release artifacts, which matter more than usual
  because Alpha installers are unsigned.
- **Documentation** reorganised into `docs/wiki/`, with an installation
  guide, a quick start, a user guide, known limitations, upgrade and
  data-retention guidance, and the development roadmap.
- **Repository governance**: contribution guide, security policy, support
  guide, structured issue forms and a pull-request template.
- **Continuous integration** running lint, types and tests on Windows and
  Linux, plus a packaging smoke test; and a release workflow that produces a
  *draft* release and never publishes on its own.
- **Compatibility metadata** in the diagnostic bundle: release channel,
  build identifier and the expected database schema version, so an Alpha bug
  report can be triaged.

### Known Limitations

The full list, with the distinction between *implemented and tested*,
*implemented but synthetically tested*, and *not yet qualified*, is in
[Known Limitations](docs/wiki/Known-Limitations.md). The ones that most
affect an Alpha evaluation:

- **Real examination-data qualification is incomplete.** Every workflow has
  been validated against synthetic data only. No real attendance workbook
  and no real scanned cohort has been processed end to end.
- **Per-set attendance and set-aware reporting are synthetically tested
  only.** The examination-sets enhancement's Part 1 (project configuration)
  is implemented and tested; Part 2 (per-set attendance, set-aware
  reporting) is implemented but awaits real-data validation.
- **The 100,000-sheet qualification campaign has not been run.** The harness
  is complete and validated at reduced scale, including real forced kills
  and recovery, but the full-scale run has not been executed.
- **The installer is unsigned.** Windows SmartScreen will warn. Code signing
  is a Phase 11C hardening item.
- **Clean-machine installation has not been verified.** The installer has
  been installed, launched and uninstalled successfully on the development
  machine; a machine with no Python and no build tools has not been tested.
  A substitute was run and passed — a static import audit of every binary in
  the bundle (0 unresolved DLL imports, Visual C++ runtime bundled) and a
  launch of the installed application with no Python on the `PATH` and the
  `PYTHON*`/`QT*` environment variables cleared. That rules out the two most
  common packaging defects but is not the same test; see
  `docs/release/CLEAN_MACHINE_TEST.md`.
- **No lazy table models for Results, Resolve and Attendance.** The backend
  handles 100,000 rows; those three *displays* have not been optimised for
  it.
- **Result-workbook generation is untested at stress scale.** The stress
  dataset has no roster, answer key or result template, and inventing them
  would measure a fabricated scenario.
- **Windows only.** The engine and its tests are platform-neutral, but the
  packaging, the installer and the GUI validation are Windows-specific.
- **PDF export needs LibreOffice** installed separately; without it the
  XLSX output is still produced.

### Compatibility

- Project format version: **2**
- Database schema version: **9**
- Supported Windows versions: **Windows 10 1809 (build 17763) or newer,
  64-bit**. Verified on Windows 11; older versions are the floor the bundled
  Qt 6 runtime supports rather than versions that have been tested.
- No upgrade path is promised between prerelease versions. Back up any
  project you care about before installing a new Alpha — see
  [Upgrading OMRFlow](docs/wiki/Upgrading-OMRFlow.md).

---

# Development history

The sections below were written as each development phase completed, and are
kept because they record *why* decisions were made, not only what changed.
All of it is part of `0.1.0-alpha.1`.

### Changed — application shell and navigation

The main window was reorganised into four bands — a compact branded header,
a horizontal workflow navigator, the current stage's page, and a status
footer. No recognition, scoring, attendance or reporting behaviour changed,
no project or template format changed, and existing projects open exactly as
before. Full detail: `docs/ARCHITECTURE.md` ("The application shell").

- **The permanent left navigation sidebar is gone.** Its fixed 190 pixels of
  width now belong to the pages, which matters most on Template, Calibrate,
  Scan and Resolve, where sheet images are inspected at zoom. The window's
  minimum width dropped from 960 to 720 with it.
- **The permanent File / Tools / Help row is replaced by one menu button** in
  the header. The menus themselves are unchanged and are not reimplemented:
  the same `QMenu` objects, the same actions, the same nesting (*File > Open
  Recent*, *Tools > Developer / Testing*) and the same shortcuts, now opened
  from the button instead of from a bar.
- **A responsive chevron workflow navigator** across the top, showing all
  nine stages as a connected process. It chooses one of four layouts — one
  row, two rows, a two-column grid of tiles, or a scrolling strip — by
  measuring the nine labels in the font actually in use. The font is never
  reduced, no label is ever clipped, and no stage is ever hidden; a larger
  Windows text size changes the layout instead. There is no
  screen-resolution constant anywhere in the shell.
- **The Project page is a dashboard**: the open project (or a "no project is
  open" panel offering Create and Open) beside a narrower column holding
  *Getting Started* and *Recent Projects*. It stacks into one column
  according to its own width, independently of the navigator — the two have
  genuinely different thresholds and never share a breakpoint.
- **Recent Projects** is a real list, backed by the same configuration entry
  as *File > Open Recent*, so the two cannot disagree. A project that has
  been moved or deleted is still listed, disabled, and says why.
- **A status footer** showing the real build version and the repository's
  actual MIT licence (both read from package metadata, neither typed in), the
  developer credit, and the application's status. The status has exactly two
  values, *Ready* and *Processing*, because those are the two states OMRFlow
  genuinely distinguishes; it is always a word, never only a coloured dot.
- **A design system** (`omr_scanner.gui.theme`): one accent (`#AC1F24`) on a
  white and neutral-grey ground, with every colour, spacing step, radius,
  icon size and type size named once. The tokens import no Qt, so the scale
  and the WCAG contrast ratios are verified in the fast unit suite; a test
  fails if a hex literal is typed into a stylesheet. A global stylesheet now
  also reaches the dialogs Qt constructs itself (`QMessageBox`,
  `QFileDialog`), which no per-widget styling could.
- **`ScanPage.processing_changed`**: emitted when a batch starts or stops, so
  the footer can show *Processing* without polling. Emitted only on a change,
  from the method that already runs at exactly those moments.
- Twelve further Lucide icons, downloaded unmodified from the same pinned
  upstream commit as the existing ones and listed in their README.

### Fixed — found while building the shell

- A horizontal scrollbar could appear in the navigator's one-row layout after
  a resize that passed through a narrower width, inside a band whose height
  was computed without one — clipping the bottom of every chevron. Only the
  scrolling layout may show a scrollbar now. Found by looking at a screenshot
  from a real GUI session; every geometry assertion had passed.
- `Color.TEXT_TERTIARY` was set to a grey that fails WCAG AA (4.45:1 on white,
  4.27:1 on the sunken surface) while its own docstring claimed it passed.
  Darkened to `#6E6E73` (5.07:1 and 4.86:1). Caught by the contrast test,
  which computes the ratios rather than trusting the comment.
- `QMenu.exec()` and `QToolButton.showMenu()` both spin a nested modal event
  loop that only a user can end, so the first versions of "View All" and the
  application-menu opener hung the test suite. Both use `popup()` now — the
  fourth time this project has met the modal-in-a-testable-method defect, and
  the first time outside a dialog.

### Added — Phase 10

Integration, Recovery & Production Hardening: the pipeline survives abrupt
termination, detects its own damage, avoids silent duplication, and
demonstrates that its architecture scales to a 100,000-sheet examination.
No recognition, scoring or reporting rule changed. Full detail:
`development/PHASE_10_HANDOFF.md`.

- **`omr_scanner.services.scan_provenance`**: streaming SHA-256 content
  hashing (bounded memory regardless of file size), exact-duplicate-scan
  detection, source-scan availability classification (present/missing/
  changed), and hash-verified relinking of a moved scan. Wired into the
  Scan page's background worker thread, never the GUI thread.
- **`omr_scanner.services.project_lock`**: a second OMRFlow process cannot
  open a project another already has open for writing. A lock left behind
  by a crash is never removed automatically; the operator is shown who (or
  what) held it and chooses cancel, read-only, or an explicit override.
- **A genuine SQLite read-only connection mode**
  (`database.engine.open_project_database(read_only=True)`), refusing every
  write at the database level, not by application convention alone.
- **`omr_scanner.services.project_backup`**: snapshots via SQLite's own
  online backup API (safe against a live database, never a raw file copy),
  with a manifest written only after the backup finishes and is hashed, so
  an interrupted backup can never be mistaken for a complete one.
- **`omr_scanner.services.project_health`**: an on-demand comprehensive
  check (structural integrity, foreign keys, schema version, stale jobs,
  source-scan availability, unresolved Phase 6/7 exceptions, sets missing a
  verified Phase 8 key, backup presence, free disk space) with deliberately
  no repair action.
- **Reprocessing** (`services.batch_store.mark_for_reprocessing` and its
  `reprocess_failed_scans`/`reprocess_batch` wrappers): a sheet's superseded
  machine reading is archived, append-only, before it is reset to `pending`
  — reprocessed twice, it keeps both readings on record.
- **Worker recycling and configurable OpenCV threads**
  (`config.processing.ProcessingSettings`), exposed under *File → Settings →
  Advanced*.
- **`omr_scanner.evaluation.stress_dataset`**: a deterministic,
  index-addressable synthetic-sheet generator for the mandatory
  100,000-sheet stress test — sheet *N* reproduces independently from
  `(seed, N)` alone, across 15 case kinds.
- **`omr_scanner.evaluation.stress_runner`** and
  **`omr_scanner.tools.benchmark_stress`**: bounded-disk-usage orchestration
  reusing the unmodified batch pipeline, and a headless CLI to run or resume
  a stress batch of any size, with telemetry and a JSON report.
- **`omr_scanner.evaluation.qualification`** and
  **`omr_scanner.tools.phase10_qualification`**: the 100,000-sheet release
  qualification as one headless, unattended, resumable command
  (`preflight`/`run`/`resume`/`status`/`report`) in place of a manual
  kill-by-hand procedure. It runs an uninterrupted reference run plus five
  **independent** forced-kill runs — one fresh project each, killed at 1%,
  25%, 50%, 75% and 99% of durably-committed sheets — captures the
  pre-kill committed set *from outside the process it then kills*, and
  judges each run against fifteen release-blocking assertions that are
  never downgradeable to warnings. Resumable at stage granularity, with
  self-contained telemetry and JSON/Markdown reports that refuse to say
  QUALIFIED for a reduced-scale or reference-only campaign. See
  `docs/phase10_qualification.md`. **The full-scale campaign itself has not
  been run**; the harness is validated end to end at reduced scale.
- **`benchmark_stress --submission-log`** and an `on_submit` hook on
  `stress_runner.run_stress_batch`: the `batch_index` of every sheet a run
  hands to recognition, flushed per chunk. This is what makes "no
  already-committed sheet was re-read after the restart" a *measurement*
  rather than an inference — final row counts cannot tell a correct resume
  from one that silently reprocessed 20,000 sheets.
- **Tools → Developer / Testing → Run 100,000-Sheet Stress Test…**
  (`gui.stress_qualification_dialog`, `gui.stress_qualification_monitor`):
  a launcher and read-only monitor for the command above, holding no
  stress-test, assertion or reporting logic of its own. The campaign runs
  detached, so closing OMRFlow does not stop it; *Stop Safely* asks it to
  stop between runs, which is recorded as its own outcome and never as a
  failure.
- **`gui.health_dialog.ProjectHealthDialog`**: one dialog, *Tools → Project
  Health / Recovery…*, for both the health check and backup/restore.

### Fixed — Phase 10 (found during its own testing, before release)

- A modal-dialog-in-a-testable-method hang was designed around, not
  reintroduced, for the new project-lock-conflict dialog — the third time
  this defect class has been specifically guarded against (Phases 8 and 9
  each found and fixed a real instance).
- `ProcessPoolExecutor`'s own `max_tasks_per_child` parameter was found, by
  a minimal reproduction with no OMRFlow code involved, to hang permanently
  on this platform after one worker-recycle generation. Worker recycling is
  implemented instead as a sequence of short-lived pools.
- The stress-test virtual source-path scheme (`stress://seed/index`) did
  not survive a `pathlib.Path` round trip on Windows, silently losing its
  own prefix. Fixed by choosing a path-separator-free identity string.
- The benchmark CLI's first version closed only a `ProjectDatabase`, never
  the `ProjectSession` that holds the project lock — every run after the
  first refused to open, even after a clean exit.
- Killing the batch coordinator process left its worker processes running,
  orphaned — observed directly during forced kill/resume testing, with real
  two-hour-old orphans found on the developer machine. Never a data-integrity
  problem (workers have no database write access), but each one holds a CPU.
  **Fixed** by `omr_scanner.services.process_containment`: on Windows the
  pool is placed in a Job Object with
  `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, so the workers die with the
  coordinator whether or not anything asks them to. Verified against real
  orphans and against a negative control, and asserted on every forced kill
  the qualification campaign performs.

### Fixed — Phase 10 qualification harness (found by its own validation)

- **A kill run passed every recovery assertion against an empty evidence
  set.** The telemetry sampler's live counts were not cleared between runs,
  so the next run's kill condition was satisfied by the previous run's final
  count the instant it started: the run was killed before committing a
  single sheet, and "no already-committed sheet was re-read" was trivially
  true of nothing. Fixed three ways — the counts are cleared per run, a new
  `kill_reached_requested_checkpoint` assertion requires the kill to have
  landed near where it was asked to with real committed work to protect, and
  the no-reprocessing assertion now requires both sets to be non-empty
  rather than merely disjoint. A vacuous pass is worse than a failure,
  because it looks like evidence.
- `application_invariants` required `HealthReport.is_ok`, which is False for
  a mere *warning* — and a stress project legitimately has no answer key and
  no backup for its whole life. It now fails only on error-level or critical
  issues, and reports every warning rather than swallowing it.
- Preflight's stale-lock check refused to start any campaign at all, because
  the campaign takes its own lock before running preflight. It now asks
  whether another *live* orchestrator holds the directory.
- The monitor reported "see the report for the details" about a failure
  whose details it was holding, when a state file's recorded config was
  missing or malformed.

### Added — Phase 9

Result Management & Reporting: Phase 8's stored marks become the workbooks an
examination office files — per set, independently, from a copy of the
office's own result/absentee template. Full detail:
`development/PHASE_09_HANDOFF.md`; operator description: `docs/reporting.md`.

- **A set's own result template is authoritative for its roster.** Order,
  Roll No., name and existing absentee markers are the template's; Phase 7/8
  supply attendance and marks. This is why an absentee can appear on a
  report at all — nothing in Phases 1-8 records which set an absent
  candidate (who has no script) was assigned to.
- **`omr_scanner.domain.reporting`**: standard competition ranking
  (`compute_ranks`, checked against the brief's own `90, 88, 88, 85 → 1, 2,
  2, 4` example), the dynamic `RANK.EQ` formula generator (never a hard-coded
  column or row range), spreadsheet-injection mitigation for user-controlled
  text, and the readiness-issue vocabulary.
- **`omr_scanner.services.report_template`**: reads a real institution's
  workbook — header-row detection tolerant of decorative title rows, column
  mapping that reports ambiguity rather than guessing (reusing Phase 7's own
  identifier normalisation and header-matching algorithm, promoted to public
  names for exactly this reuse).
- **`omr_scanner.services.report_readiness`**: cross-checks a template's
  roster against Phase 7's reconciliation and Phase 8's scoring, producing
  every disagreement as a named, addressable issue — a missing candidate, a
  duplicate Roll No., an absentee-status mismatch, a present candidate with
  no score — never silently concealed.
- **`omr_scanner.reporting.excel`**: builds Rollwise (populated in place
  inside a *copy* of the template — the original is proven, by SHA-256,
  never opened for writing), Meritwise (sorted by mark descending, Roll No.
  ascending as a deterministic tie-break), Summary, Answer Key and
  Processing Log sheets, plus header/logo/font/page-setup layout that
  changes nothing when left at its defaults.
- **`omr_scanner.reporting.pdf`**: a dependency-injected PDF exporter
  abstraction over LibreOffice's headless conversion (which is what actually
  recalculates the `RANK.EQ` formulas before rendering); reports plainly,
  never pretends to succeed, when no PDF engine is available.
- **`omr_scanner.services.report_store`**: per-set template and layout
  persistence, the append-only `GeneratedReport` audit trail, and
  **regenerate-never-patch** orchestration — every generation rebuilds the
  whole workbook from Phase 7/8's current stored state.
- **Never silently overwrites an existing report.** A second generation
  writes `<name>_1.xlsx`; the first file is untouched.
- **The Reports stage**: a per-set overview table, template
  association/validation, a report-layout dialog, background generation with
  progress, and "Generate All Sets" — one set's failure never hides
  another's success.
- **Phases 1-8 are untouched.**

### Fixed — Phase 9 (found during its own testing, before release)

- **An automatic worker-completion callback could hang the application
  indefinitely.** `ReportsPage._on_generated` opened a modal `QMessageBox`
  summary whenever a generation run included a blocked or failed set — a
  routine outcome, not an exceptional one — and nothing in an automated or
  headless context could ever dismiss it. The same defect class Phase 8's
  `ResultsPage._on_scored` was fixed for during that phase's own audit,
  rediscovered independently here. Replaced with an inline status label; a
  genuine worker exception is still shown, as text, never as a blocking
  dialog.

### Fixed — Step 4 Scan GUI readability/layout refinement

The left-hand control column on the Scan stage (Template, Scans, Processing,
Output) had no scroll area, so its combined natural height - about 900
logical pixels, nearly half of it the Processing group's seven action
buttons, status line and progress readout - became the whole page's minimum
height. On any window shorter than that (a smaller laptop panel, a restored
rather than maximised window, or higher Windows display scaling), Qt had no
choice but to compress every widget in the column below its own size hint,
which is what made Processing's button labels and icons overlap and clip.

The column now lives in its own scroll area, so it always lays out at full,
uncompressed size; a short window scrolls it instead of squeezing it. The
splitter separating it from the preview and results panels no longer lets a
dragged divider collapse it either. Presentation only - no processing,
multiprocessing, cancellation, resume, retry, reprocessing or conflict-review
behaviour changed. `src/omr_scanner/gui/scan/page.py`.

### Added — Phase 8

Answer-Key & Scoring Engine: recognised answers become marks that can be
defended — **reproducible from stored inputs, traceable to the exact key
revision that produced them, and recomputed rather than patched when a rule
changes**. Full detail: `development/PHASE_08_HANDOFF.md`; operator
description: `docs/scoring.md`.

- **A canonical answer string**, one character per question in question order:
  the template's own option labels, `_` for a blank, `?` for a **confirmed**
  multiple. Question *N* is character *N*, always — never compressed, never
  shortened by a blank.
- **An unresolved reading is not a `?`.** A sheet still in the Phase 6 queue
  **blocks** scoring, naming the question, rather than being marked as a blank
  or as a multiple nobody has actually looked at.
- **`omr_scanner.domain.scoring`**: the arithmetic, as pure functions over
  value objects. `score_answers` reads no clock, no configuration and no
  database, which is what makes "recompute, never patch" testable.
- **Exact arithmetic.** Every mark is a `fractions.Fraction`; a decimal typed
  into the configuration is read with `Fraction(Decimal(text))` and never
  through `float`. `Decimal` was rejected because `1/3` has no terminating
  decimal expansion and the 1-per-3 rule is a published marking scheme.
  Rounding happens **once**, at the end, for display, and never feeds back.
- **`omr_scanner.services.answer_key`**: reading a key from text or from a
  scanned solution sheet, through the *existing* recognition engine. Spaces,
  line breaks and commas are ignored so a key pastes out of a spreadsheet;
  **anything else is reported**, because a key silently shortened by one stray
  character marks every candidate against the wrong questions from there on.
- **Validation that names the question** and reports every problem at once:
  *"The answer key contains 98 answer(s), but this template contains 100
  questions. Please add answers for Questions 99-100."*
- **One independent key per question-paper set**, with set codes never assumed
  to be one character. A candidate is marked against **their own** set's key;
  there is no fallback, ever.
- **Verification before scoring.** A key is a draft until a named person checks
  it — including one read off a solution sheet, because recognition completing
  does not make a key right. Blanks and double marks on a solution sheet are
  listed and must be dealt with first.
- **Revisions.** A verified key is never edited: correcting it creates the next
  revision and supersedes the old one, which is **kept**, because results point
  at it. Revision numbering is owned by the store, so two operators cannot both
  create "revision 2".
- **Wrong questions**, flagged independently per set. Every scored candidate
  receives full credit whatever they marked — right, wrong, multiple or blank —
  and **no deduction is ever applied**. The rule is checked *first*, above the
  blank and multiple rules, which is the ordering an implementation that
  checked "blank first" gets wrong.
- **Four negative-marking modes**: none, a fixed deduction, 1 mark per 3 wrong,
  1 mark per 4 wrong. The last two deduct exactly `1/3` and `1/4` of a *mark*,
  and **fractional penalties are never truncated** — one wrong answer costs
  `1/3`, not nothing. Multiple answers default to the incorrect penalty and are
  separately configurable.
- **A configurable minimum total**, recorded in the policy rather than
  hard-coded, and applied **once** at the end so a mid-paper dip is
  recoverable. A result can therefore say whether it was clamped.
- **`CandidateResult` stores its inputs**, not just its mark: the answer
  string, the machine's own string, the set, the key revision and the policy
  revision. **Every result records the exact revisions used**, so a later key
  never retroactively changes what an earlier mark was computed from.
- **The per-question breakdown is regenerated, not stored.** A million rows for
  a ten-thousand-candidate batch would be a second copy of the truth that could
  contradict the total; rerunning the same pure function cannot.
- **An absent candidate has no mark**, not a zero — zero would be
  indistinguishable from somebody who sat the paper and answered nothing.
- **Staleness.** Changing a key, a rule, an answer, a set or a reconciliation
  makes affected results stale. They **keep their mark** — a true record of
  what the earlier inputs produced — and say so, and recalculating runs the
  whole scorer again. **Nothing adds a delta to an existing mark**, asserted by
  a test that corrupts a stored score and checks it is ignored.
- **A cancelled run writes nothing**, rather than leaving a batch half marked
  under two policies while claiming to be current.
- **Three additive tables, created by migration 5**: `answer_key_revision`,
  `scoring_policy_revision` (marks stored as exact rational strings) and
  `candidate_result`.
- **The Answer Key stage**: set and revision choosers, the key as text and as a
  question-by-question table driven by one model, wrong-question flags,
  validation, save and verify.
- **The Results stage**: a scoring-configuration dialog with a worked-example
  preview, a pre-scoring check listing every blocked candidate at once, batch
  marking off the GUI thread with progress, a filterable results table, and a
  per-question detail showing what the machine read beside what was scored.
- **Phases 5, 6 and 7 are untouched.**

### Fixed

- **An unread question-paper set was reported as a missing answer key.**
  Recognition assembles a field value with `_` for an unmarked position, so a
  blank set code arrived as `"_"` and produced *"no verified answer key for
  Set _"* — sending an operator to look for a key when the problem was the
  sheet. It now reports that no set was read. (Found by inspecting a Phase 8
  screenshot.)
- **The Results page listed the verified keys only when the project was
  opened**, so a key verified on the Answer Key stage left it saying "none".

### Fixed — Phase 8 independent audit

Found by mapping the phase brief onto the code and checking behaviour rather
than names. The suite was green before and after; none of these was caught by
an existing test. Detail in `development/PHASE_08_HANDOFF.md` §11a.

- **A key written for a differently numbered paper withdrew no questions at
  all.** `score_answers` took the first printed question number from its caller
  and never compared it with the key's own. Because `wrong_questions` holds
  *printed* numbers, a key written for a paper starting at question 1 and used
  against one numbered from 101 lined its answers up perfectly and silently
  granted nobody the credit the examiners had granted. It is refused now, and
  reported as a blocked candidate with a sentence rather than a traceback.
- **A candidate recorded absent whose script had turned up was filed as
  "Absent".** That contradiction is Phase 7's to settle; recording it as an
  outcome answered the question by ignoring it and left a real script unmarked.
  Only a *confirmed* absence is an outcome now.
- **Verifying an answer key did not reach the stage that uses it.**
  `key_saved`, `key_verified` and `policy_changed` were emitted with nothing
  connected to them, and `offer_set_codes` had no caller at all, so the Results
  stage went on reporting "Verified answer keys: none" with freshly stale
  results shown as current. The Results stage also learned its batch only when
  a project was *opened*, so a batch scanned during the session was invisible
  to it and "Calculate Results" refused to run.
- **A template edit penalised the candidates.** A sheet read when the paper
  offered `A/B/C/D/E` and marked against a template since cut to `A/B/C/D` held
  an `E` the canonical string could not name. It became `?` — which attracts
  the multiple deduction — so a candidate lost marks for somebody else's edit.
  Such a sheet blocks now and asks to be read again.
- **A deduction for a multiple answer was stored, previewed and then
  ignored** outside the fixed mode, although the dialog could save exactly that
  combination. It applies in every penalising mode now, and the field is
  offered in all of them.
- **A result that could not be scored went on asserting a problem that had been
  fixed** — *"no verified answer key for Set C"*, after the key was verified.
  Its recorded reasons are compared against the reasons it would be given now.
- **Opening and saving the scoring configuration could rewrite an exact rule.**
  A blank mark of `1/3` came back as `3333/10000` through the spin box's
  `float`, creating a revision nobody asked for and making every result stale
  under a rule that was never typed. Untouched fields keep their exact value.
  An unparseable field also no longer becomes a silent zero, which was
  indistinguishable from an operator typing one.
- **Verification applied to the stored revision while the editor could show
  something else**, so editing the key and pressing Verify locked the older
  text and discarded the edit without saying so. The button is disabled while
  the editor holds unsaved changes.
- **The Results stage read the whole batch twice per refresh**, once for the
  table and again for the summary line above it.
- A **cancelled** run now says so in the summary instead of looking like a
  finished one, and a run that finishes while the stage is shutting down is
  dropped rather than redrawing a table whose widgets are going away.

### Added — Phase 7

Candidate & Attendance Reconciliation: the candidate list an examination office
already holds is imported, the scanned scripts are matched against it, and
every discrepancy becomes an explicit exception somebody has to look at.
**Nothing is dropped, merged or silently chosen between.** Full detail:
`development/PHASE_07_HANDOFF.md`; operator description:
`docs/reconciliation.md`.

- **Four values are kept independently traceable**: what the roster file said,
  what recognition read, what an operator decided, and the effective value that
  follows. Only the last is computed. `registered_candidate` is write-once and
  the machine's reading is never overwritten, so overriding an attendance or
  reassigning a script can never cost the record of what it changed *from*.
- **`omr_scanner.domain.reconciliation`**: the vocabulary — seven
  classifications, five issues that can co-occur, four attendance states, nine
  actions and nine reason codes, with the operator-facing wording on the enum
  rather than scattered through the interface.
- **`omr_scanner.services.candidate_import`**: CSV and `.xlsx` (via
  `openpyxl`; pandas deliberately not used for a single pass over a
  spreadsheet). Worksheet selection, a preview of the real file, and a column
  mapping the operator confirms — **Candidate ID** required, **Name** and
  **Marks / Attendance** optional.
- **A marks column doubles as attendance**: `ABSENT` or `ABS`, any case, any
  spacing, means absent; anything else — including a blank cell and a mark of
  zero — means not marked absent. Compared as **whole tokens**, so `ABSENTEE`,
  `ABSENCE` and `ABS123` are not absences. The column name is never
  hard-coded: `Total (90)` matches because `total` does.
- **Candidate IDs are identifiers, not quantities.** An Excel cell holding
  `15000001` imports as `"15000001"`, never `"15000001.0"`; a non-integral
  value is left alone rather than rounded, because rounding is how two
  candidates become one; text IDs and leading zeros pass through untouched.
- **It refuses to guess.** Two columns that equally name a candidate ID stop
  the import and ask; a repeated candidate ID stops it with the ID and both row
  numbers, because the file states two different facts about one person. A
  failed import leaves **nothing** behind.
- **Every malformed input fails readably** rather than crashing: corrupt
  workbook, a zip that is not one, empty worksheet, header-only file, legacy
  `.xls` (with the two-click fix), unsupported extension, malformed CSV, UTF-8
  BOM, a mapping naming one column twice.
- **`omr_scanner.services.reconciliation`**: one pure, deterministic function
  over value objects. No clock, no config, no database — which is what lets the
  rules be tested as a table and makes a re-run idempotent.
- **Seven classifications**: Matched, Absent confirmed, Unknown candidate ID,
  Duplicate script, Present but no script found, Marked absent but script
  found, and **Candidate ID not yet resolved** — kept distinct so a roll number
  still awaiting review on the Resolve stage is never reported as an unknown
  candidate. The two need different actions.
- **Conditions that co-occur are both reported.** A candidate marked absent
  with two scripts carries both issues; the headline is chosen by documented
  precedence and never replaces the set. An architecture holding one status
  would make a physical script invisible.
- **Six additive tables, created by migration 4**, plus `entity_type` and
  `entity_id` on `audit_event` so a decision about a candidate or a script is
  recorded in the **same append-only ledger**, under the same triggers, as a
  decision about a recognition conflict. Existing audit rows were
  **deliberately not backfilled** — an `UPDATE` there is aborted by those
  triggers, so the new column's default was chosen to be already correct.
- **Resolution that never destroys**: assign a script to the right candidate,
  set an accidental re-scan **aside** (its scan row, recognition result, reason
  and audit trail all kept — never deleted), nominate the working script,
  override attendance, or accept an exception as-is. Every action needs a named
  operator and a reason.
- **Cascades are surfaced, not hidden.** Every decision re-runs reconciliation,
  so assigning a script to a candidate who already has one reports the new
  duplicate at once rather than at export time. An entry whose issues a
  decision did not clear stays **open**; being touched is not being fixed.
- **Reconciliation output is a cache, decisions are the input.** Entry and
  script rows are rewritten wholesale on every run, so a stale classification
  cannot survive a roster change; operator decisions live in their own table
  and steer the next run.
- **Re-importing supersedes rather than merges**, after a warning. The old
  roster and every decision taken against it are kept — an audit trail pointing
  at a deleted roster explains nothing.
- **The Attendance stage** (`omr_scanner.gui.attendance`), no longer a
  placeholder: roster bar, live summary counts, a table filtered and counted in
  SQL, a detail panel listing every script including set-aside ones, the
  entry's full history, and the decision panel. Import and reconciliation both
  run off the GUI thread.
- **Download Sample Template…** hands the operator a packaged example workbook
  containing placeholder data only. It lives **inside** the package and is read
  through `importlib.resources`, so it works in a wheel and a frozen build —
  the top-level `resources/` directory is dev fixtures and is never shipped.
- **No candidate name, ID or mark reaches an application log**, enforced by 18
  dedicated tests, a grep that fails if a Phase 7 module formats candidate data
  into a log call, and a smoke check that captures the root logger through a
  whole import-reconcile-assign cycle. Even an unexpected exception is logged
  by type only.
- **Phases 5 and 6 are untouched.** The worker pool, cancellation, resume and
  progress are exactly as they were — asserted by reconciling the same sheets
  read on 1 worker and on 4 and comparing, with the reported worker count
  checked so the comparison cannot be between two sequential runs.

### Fixed

- **A candidate's roll number could reach the application log.** With renaming
  on, `batch_processor` logged the *destination* file name of each copied
  scan — which is the roll number. Two log lines now omit it. (Phase 3 code;
  found while making the Phase 7 privacy rule executable.)
- **A superseded background worker was never joined.** Dropping the reference
  to a still-running `QThread` leaves a thread whose parent is later destroyed,
  which aborts the process with no traceback. The Resolve page (Phase 6) and
  both Phase 7 workers now track every worker and join all of them on
  shutdown, not just the most recent.

### Added — Phase 6

Conflict Detection & Human Resolution: everything recognition was unsure about
now becomes a reviewable queue, and every decision a person makes is recorded
against their name — **without the machine's own reading ever being
overwritten**. Full detail: `development/PHASE_06_HANDOFF.md`; operator
description: `docs/conflict_review.md`.

- **`omr_scanner.domain.review`**: the pure vocabulary, with no Qt, no database
  and no OpenCV in it — `ConflictType` (22 members, each knowing its own scope,
  whether it is a processing failure rather than a value, and whether it can be
  corrected), `ConflictState`, `ReviewAction`, `ReasonCode`, `FieldRef`,
  `MachineObservation`, `Provenance`, `ReviewCounts`. Putting the taxonomy in
  the domain layer is what lets the GUI build a type filter and the exporter
  read a provenance without either importing the other.
- **`omr_scanner.services.conflict_policy`**: the single, deterministic place
  where a recognition result becomes conflicts. It reads the engine's own
  `needs_review` judgement — which the decision layer computed from **the
  template's own** `ambiguity_margin` and `min_confidence` — rather than
  introducing a second opinion with new numbers. Calibrating a template in
  Phase 4 therefore moves the conflict queue with it. Pure functions: same
  result in, same conflicts out.
- **Two additive tables, created by migration 3**: `review_conflict` (one thing
  on one sheet to look at, with the machine's observation snapshotted for
  querying) and `audit_event` (the append-only ledger). Conflict identity is
  `(batch_id, scan_id, conflict_type, zone_id, group_key)` under a unique
  constraint, so re-running, resuming or retrying a batch **updates** conflicts
  instead of creating a second set.
- **`omr_scanner.services.review_store`**: the repository. One write path for
  events (`_append_event`) and no update or delete for them at all. Every
  decision is one transaction — the event and the state change commit together
  or neither does.
- **The effective value is projected, not stored.** There is no `resolved_value`
  column. `provenance_for` folds a conflict's ordered events over the machine's
  reading, so a correction, a reopening and a second correction each *add* to
  the record. Reopening restores the machine's value while keeping the
  superseded correction, its reviewer, its reason and its timestamp. A stored
  column would have been a third copy of the truth to keep in step; a fold
  cannot drift.
- **Append-only enforced three ways** (not by developer discipline): no update
  or delete on the service surface, none anywhere in the application, and two
  SQLite triggers that `RAISE(ABORT)` on any `UPDATE` or `DELETE` of
  `audit_event`. The table deliberately carries **no foreign key**, so the
  record that a named person decided something outlives the row it was about —
  and so Phases 7-9 can audit into the same ledger without a schema change.
- **The Resolve stage** (`omr_scanner.gui.review`), no longer a placeholder: a
  queue filtered by state, type and a search over student ID and file name,
  with live counts; and a workspace showing the disputed bubbles **zoomed**, the
  whole **normalised** sheet, and **the original scan** — the last with the
  field located through the recognition engine's own inverse homography rather
  than a second projective calculation in the GUI. Overlays are Phase 4's.
- **The evidence panel** shows what the machine saw, its status, its decision
  score and each option's measured **fill score**, labelled as a coverage
  measurement and never as a "probability".
- **Accept / Correct / Defer / Reopen**, each requiring a named reviewer (*File
  > Settings > Reviewer*, remembered between sessions) and each correction a
  reason. A correction without a name is refused outright. Keyboard: ← / → to
  step, **Enter** to accept, **D** to defer — deliberately no shortcut for
  choosing a value.
- **Duplicate student IDs detected across the whole batch**, in the coordinator
  after the run, because a duplicate is not a property of one sheet and a worker
  process must not open the database.
- **Processing failures are distinguished from ambiguous values.** A corrupt
  file or a sheet that would not register offers acknowledgement and deferral
  and no value buttons, because `A`/`B`/`C`/`D` is not an answer to an
  undecodable JPEG.
- **Special machine values are preserved.** A double mark exported as `B-D` is
  still `B-D` in the ledger after a reviewer decides it meant `B`.
- **CSV export** gained `value_source` (`machine` / `human`) and
  `unresolved_conflicts`, both appended after the existing columns. Resolutions
  reach the export through one function and nothing else computes them.
  Exporting a batch with conflicts still open **warns and states the count**; it
  does not block, because an interim export is legitimate.
- **`ScanResult.source_transform`**: the inverse homography the engine already
  computed, now carried on the result. Added so the original scan can be
  highlighted from the engine's own geometry; older stored results default it
  and still load.
- Review re-reads the one selected sheet in a background thread rather than
  storing per-bubble evidence for a whole batch — five hundred bubble records
  per sheet is most of a gigabyte over ten thousand sheets. Recognition is
  deterministic, so the evidence reproduces exactly. The same sheet is not
  decoded twice while walking its own conflicts.
- **Phase 5 is untouched.** The worker pool, worker count, cancellation, resume,
  retry and progress reporting are exactly as they were; detection runs in the
  coordinator, after the batch.

### Added — Phase 5

Batch Scan Processing Pipeline: a batch is now **durable and resumable**. With
a project open, every scan's result is written to the project database as it
finishes, so a run that is cancelled, closed or killed is continued rather than
restarted. Full detail: `development/PHASE_05_HANDOFF.md`; operator
description: `docs/scan_workflow.md` §11-§13.

- **Two additive tables, created by migration 2**: `scan_batch` (one run - its
  folder, template, both template fingerprints, engine version, settings and
  lifecycle status) and `batch_scan` (one row per sheet - status, attempt count,
  recognised roll and set code, output name, failure reason and a
  machine-readable error category, timings, and the full `ScanResult` as JSON).
  The result is stored through `ScanResult.to_dict()` - already a versioned,
  round-tripping contract - rather than exploded into columns that would need a
  migration every time recognition gained a measurement.
- **`omr_scanner.services.batch_store`**: the repository layer, with no Qt and
  no recognition in it. Attached to a run through
  `process_batch`'s **existing** `on_result` hook, so a caller with no project
  - a test, the benchmark, `python -m omr_scanner.tools.recognise` - runs
  exactly the code path it always did. `batch_processor` still knows nothing
  about a database.
- **Incremental persistence, in bounded groups.** Results are committed every
  25 sheets or every 2 seconds, whichever comes first: one `fsync` per sheet
  dominates a run on a spinning disk or a synchronised folder, and this bounds
  what an abrupt termination can cost to a second or two of finished work. The
  bound is asserted by a test, not merely intended.
- **Resume Batch** processes only the scans that were never finished, in batch
  order - so duplicate-identifier suffixes stay stable across an interruption.
  **Retry Failed** re-reads the failures and only those, incrementing each
  scan's attempt count.
- **Crash recovery on project open.** Rows left `queued` or `processing` can
  only be in those states while some process owns them, and a project being
  *opened* proves none does. They return to `pending` - never to `failed`,
  because "we do not know what happened to this sheet" is not the same as "this
  sheet is bad", and marking it failed would silently exclude exactly the sheets
  a crash caught.
- **Resume refuses to mix incompatible results silently.** Resuming with an
  edited template or retuned thresholds compares the stored fingerprints
  against the current ones and states precisely what changed before asking. The
  fingerprints are the same ones Phase 4 uses for calibration staleness.
- **Closing the window mid-batch** warns, then stops the run and *waits* for it
  - the pool torn down and the last results flushed - before releasing the
  database. That order is what leaves the batch resumable.
- **A storage failure is not a recognition failure.** The batch continues (the
  remaining sheets are still worth reading, and the results stay in memory where
  they can be exported), the buffer is kept for a later retry, and the page
  reports it in a dialog at the end. A run whose results could not be written is
  never presented as a clean success. `BatchStatus.COMPLETED` and
  `COMPLETED_WITH_ERRORS` are distinct for the same reason.
- **A scan-list filter** - All / Completed / Needs review / Failed / Not
  processed. Rows are hidden, never rebuilt, because a row index *is* an index
  into the page's entries everywhere else.
- **Bounded submission in the worker pool.** `recognise_in_parallel` previously
  submitted every path up front; it now keeps at most four tasks per worker
  outstanding, so a ten-thousand-sheet batch no longer builds ten thousand
  futures before reading the first page, and cancellation responds sooner.
  Nothing else about the pool changed - same `spawn` start method, same
  per-worker initialisation, same crash isolation, same worker-count policy.
- **Original scans remain byte-for-byte unchanged**, now proved rather than
  asserted: `tests/integration/test_batch_persistence.py` hashes every input
  before a batch that includes renaming *and* a deliberately corrupt file,
  processes it, and hashes again. The same check runs in the `qtguitesting`
  smoke suite against the repository's real sample sheet.
- 72 new tests: 35 unit (`test_batch_store.py`), 17 integration
  (`test_batch_persistence.py`, covering the plan's tests A, B, C, E, F, G, H,
  I, J, K against the real engine) and 20 GUI (`test_scan_persistence.py`,
  covering D, E and L through the real page, a real project and a real
  `QThread`). Three new `qtguitesting` smoke checks. Measured throughput on 24
  real scans: 1.00x / 1.30x / 1.79x / 1.98x at 1/2/4/8 workers.

**Phase 5 makes a batch reliable and resumable. It says nothing about whether
the values it durably recorded are correct** - Phase 3 recognition remains
pending validation with a sufficiently large real-world dataset.

Phase 3 - batch scanning and recognition. A user can now read filled answer
sheets against a template: import one or many scans, have them rectified and
recognised - concurrently across CPU cores, if the machine has them - review the
result with an overlay, optionally file the images under
their detected roll numbers, and export CSV. Recognition has been validated
against one real scanned sheet and geometric variants of it, **not** against a
corpus of independently filled papers; this build must not be used for
examination processing.

### Added — Phase 4

Template Calibration & Validation. A user can now verify and tune a saved
template against representative real scans, before trusting it with a batch,
entirely by reusing Phase 3's own registration and recognition - not a second
engine. Full detail: `development/PHASE_04_HANDOFF.md`;
operator procedure: `docs/calibration_workflow.md`.

- **`omr_scanner.gui.calibration`**: a new workflow stage, **Calibrate**,
  between Template and Scan. Load a template, add or remove test scans (PNG,
  JPEG, TIFF, BMP), step through them, and run one or all through the existing
  pipeline in a diagnostic mode. A layered overlay over the rectified page:
  detected-vs-expected registration markers, bubble-sampling geometry, and
  recognised selections/scores, each independently toggled. Click any bubble
  for its field, question, centre, sampling window, raw score, active
  threshold and classification. A field filter (All / Student ID / Set Code /
  Questions / Markers) narrows what is shown.
- **`omr_scanner.services.recognition_service.CalibrationSession`**: opens a
  scan once - load, register, measure - and can then be asked to re-decide
  against a *different* `RecognitionSettings` as many times as needed without
  repeating any of that work. Built by splitting the existing `_recognise`
  pipeline at its natural measure/decide boundary; the full pre-existing
  recognition, batch and benchmark test suites pass unchanged, which is the
  evidence nothing about ordinary recognition moved.
- **Four adjustable recognition thresholds**, and no others invented for this
  phase: `fill_ratio_threshold`, `blank_ratio_threshold`, `ambiguity_margin`,
  `min_confidence` - each a slider plus an exact numeric field. Changing one
  reclassifies every open scan, updates the overlay and the quality summary,
  and starts no worker thread and repeats no registration.
- **Non-destructive calibration.** A working value distinct from the
  template's saved value; *Reset to Template*, *Reset to Defaults* (the two
  kept visibly separate) and an explicit *Save to Template* that names the
  status about to be recorded before it writes anything.
- **`omr_scanner.services.calibration_service`**: `evaluate_calibration` - a
  four-state verdict per scan (`CalibrationStatus`: **Validation Passed** /
  **Validation Passed With Warnings** / **Needs Review** / **Calibration
  Failed**), built only from measurable Phase 3 signals already on
  `ScanResult` - registration status, geometry-class alignment warnings, the
  fraction of unusable bubbles, systematic ambiguity, near-threshold marks -
  never an arbitrary or invented check. `aggregate_calibration` rolls a
  sample up worst-status-wins. `write_calibration_report` writes a JSON
  report that says, in the file itself, what it does and does not prove.
- **Registration failure is judged first and alone.** If the existing marker
  detector cannot register a scan, every other calibration check is skipped
  and the verdict is `Calibration Failed` with no fields, answers or bubbles
  at all - never a plausible-looking wrong result from an unregistered page.
  Verified against a deliberately mismatched template on the real sample
  sheet as well as synthetic ones.
- **`OmrTemplate.calibration`**: one additive field (`CalibrationRecord`)
  recording when a template was last calibrated, against how many scans, and
  two content fingerprints (geometry, recognition settings). A later edit to
  either invalidates the record automatically
  (`OmrTemplate.is_calibration_current()`); documents saved before this phase
  load unchanged. The Scan page shows a non-blocking notice - never a block -
  when the loaded template has never been calibrated or has gone stale.
- **`MarkerView`** gained `canonical_x/y` (a detected marker reprojected
  through the same fitted homography that rectified the page) and
  `expected_x/y` (the template's own declared marker centre, in the same
  coordinate space) - both additive, both computed once from existing
  geometry, never a second calculation.
- **The sampled region is drawn, not just the printed bubble.**
  `BubbleMeasurement` records `sample_half_width`/`sample_half_height` at the
  moment it builds the sampling mask, `BubbleView` carries them, and the
  overlay has separate **Sampling** (the measured ellipse) and **Centres**
  layers alongside the printed-bubble outline. The two are genuinely different
  regions - the interior is read at 62% of the printed half-axes, which on the
  repository's real sample is 22.3 px across inside a printed 36.0 px bubble -
  and an overlay that draws one while meaning the other shows an operator a
  region recognition never looked at.
- **Registered page / Original scan** views, with overlays deliberately
  restricted to the former: overlay coordinates are canonical-page pixels, and
  painting them over an uncorrected scan would be wrong everywhere while
  looking plausible.
- **Per-position field diagnostics**: every printed column of the Student ID
  and the Set Code with its own symbol, status, fill ratio, margin and
  confidence, plus the flagged questions with the same evidence. Positions are
  iterated exactly as the template declares them, so a multi-position or
  multi-character set code is reported as what it is rather than assumed to be
  a single letter.
- **A template whose zones are displaced but whose markers still register** is
  reported as needing review rather than passing. Registration succeeds, no
  sampling window leaves the page, no alignment warning fires, and every group
  reads a confident blank from bare paper - so the existing checks are blind to
  it. Caught by a rule with no tunable constant (`NO_MARKS_DETECTED`: the sheet
  registered and not one response position carried a mark) reported as *needs
  review*, never *failed*, because a genuinely blank sheet produces identical
  evidence and the message says so.
- **`ScanPreviewView`** (already used by the Scan page) gained marker-overlay
  painting and a `clicked_scene_point` signal, reused by the Calibration page
  rather than a second image-viewer component; the Scan page's own behaviour
  is unchanged.
- 93 new tests: 38 unit (`test_calibration_service.py`, plus the reported
  sampling geometry in `test_bubble_metrics.py`), 18 integration
  (`test_calibration_workflow.py`, against the real `RecognitionEngine` and
  real templates) and 37 GUI (`test_calibration_page.py`), including a
  cross-check that the on-screen question-number label always agrees with the
  number the engine itself recognised, an overlay/image alignment check across
  three zoom levels, and a shared-data-path proof that runs the engine with a
  non-default `sample_radius_ratio` and requires the displayed sampling window
  to follow it. The `qtguitesting` skill gained a `CalibrationHarness`, five
  smoke checks and ten documented screenshot scenarios - three of them the
  sampling overlay at the top, middle and bottom of the same sheet, because a
  scale error accumulates down the page and checking one region proves nothing
  about the others.

**Calibrating a template against representative scans is not the same as
validating Phase 3's real-world recognition accuracy at scale.** This phase
makes that validation safer and more systematic to carry out on whatever real
scans an operator has; it is not a substitute for validating against a broad,
independently filled corpus, which remains Phase 3's own open item.

### Added — Phase 3

- `omr_scanner.imaging.metrics`: per-bubble measurement. An elliptical interior
  sample, a local paper estimate from an annulus around each bubble, and an ink
  threshold placed halfway between that and the page's own ink level - so a
  printed option glyph inside an empty bubble is not read as a mark, and a
  uniformly faint pencil sheet is not read as blank.
- `omr_scanner.recognition`: `models.py` (the `MarkStatus`/`FieldStatus`
  vocabulary), `decide.py` (`decide_group` - one group of bubbles to one
  `Selection`), `fields.py` (`recognise_grid_zone`, `recognise_template`).
  Blank, single, multiple, uncertain and unreadable are five distinct states
  that survive to the CSV; every threshold comes from the template.
- `omr_scanner.services.recognition_service`: `recognise_scan` - one file to a
  `ScanResult` with registration status, field values, overlay geometry and an
  optional bounded-size preview.
- `omr_scanner.services.batch_processor`: `process_batch` with per-file error
  isolation, progress callbacks and cooperative cancellation. One corrupt image
  cannot end a batch.
- `omr_scanner.services.filename_manager`: `FilenameAllocator` - decides output
  names and never touches a file. Duplicates become `_a`, `_b`, ... `_z`,
  `_aa` (bijective base-26); files already in the output directory count as
  taken; an unreliable identifier gets `UNRESOLVED_001` rather than a
  fabricated name. **No scan image is ever overwritten.**
- `omr_scanner.services.scan_import`: `collect_scan_files` - PNG/JPEG/TIFF/BMP,
  folder walking, unrelated files ignored, natural sort (`scan2` before
  `scan10`).
- `omr_scanner.services.scan_export`: deterministic UTF-8 CSV with stable base
  columns and question columns ordered by the template.
- `omr_scanner.gui.scan`: the Scan workflow stage - `page.py` (controls, scan
  list, results panel), `preview.py` (zoom/pan/fit view with a non-destructive
  recognition overlay), `worker.py` (`BatchWorker`, `PreviewWorker` - `QThread`s
  that touch no widget). The package imports no `cv2`, `numpy`, `imaging` or
  `recognition`.
- `omr_scanner.imaging.synthetic`: `AnswerBubbleSpec` and marked-bubble
  rendering, Phase 3's ground-truth generator.
- `examples/templates/ece_0000_sample.omrt` and
  `scripts/build_ece0000_template.py`: a template describing the repository's
  real sample sheet, built through the real generators.
- **Configurable multicore batch recognition.** `process_batch(..., workers=N)`
  reads several sheets at once through
  `omr_scanner.services.parallel_batch.recognise_in_parallel`, a
  `ProcessPoolExecutor` using `spawn` on every platform, with one complete page
  per worker process. Recognition results come back to the main process, which
  keeps naming, copying and recording strictly in batch order behind a single
  `FilenameAllocator` - so duplicate roll numbers, the scan list and the CSV are
  identical on any number of cores, and no two workers can ever choose the same
  output file name. Progress counts completions, so the bar advances steadily
  rather than waiting on the slowest sheet.
- `omr_scanner.config.processing`: `ProcessingMode` (Automatic / Single core /
  Custom) and `ProcessingSettings`, nested into `AppConfig.processing` and
  persisted in `omrflow.config.json`. Automatic leaves one logical CPU free and
  stops at 8 workers - a cap taken from measurement (throughput peaks at the
  physical core count and falls beyond it, while memory keeps climbing by about
  95 MB per worker); no run ever starts more workers than there are scans.
- `File > Settings...` (`omr_scanner.gui.settings_dialog.SettingsDialog`): the
  Processing section, with the detected CPU-thread count and the number of
  workers the current setting will actually use. The Scan page shows the same
  thing for the list in front of you ("124 scans - 8 parallel workers") and
  reports `Completed 46 / 100 - 8 workers` while running.
- `scripts/benchmark_batch.py`: measures batch throughput at several worker
  counts on the machine it is run on, and prints what it measured. Results for
  the development machine are recorded in `docs/scan_workflow.md` §10.
- `multiprocessing.freeze_support()` in `main()`, so a frozen Windows build
  starts workers rather than recursive copies of the application.
- 979 tests, including `tests/gui/test_scan_page.py` (the ten Scan workflows),
  `tests/integration/test_sample_sheet_recognition.py` (the real scan),
  `tests/integration/test_parallel_batch.py` (real worker processes: result
  consistency at 1/2/4 workers, ordering, duplicate-roll collisions, failure
  isolation, no orphan processes) and
  `tests/gui/test_processing_settings_gui.py`.
- The `qtguitesting` skill now covers the Scan page and the Processing settings:
  a `ScanHarness`, ten smoke checks, seven screenshot scenarios and four new
  documented scenarios.

### Added — Phase 3 developer testing tools

A template-driven synthetic dataset generator and a recognition benchmark, both
inside the application and on the command line, so recognition work can be
measured rather than guessed at.

- **`omr_scanner.evaluation.test_cases`**: the test-case vocabulary.
  `TestCaseTag` (about sixty named conditions, from `BLANK_STUDENT_ID` to
  `SCANNER_STREAK`), `CaseFamily`, `MarkPlan`, `SheetCase`, and `FieldLayout`,
  which reads identifier length, symbols, set-code structure, question count
  and option labels **from the template** so that nothing downstream assumes
  six digits and four options. `SheetBuilder` derives every expected value from
  the marks it is about to draw, in one place - the rule that stops a generator
  disagreeing with itself and the benchmark blaming the engine.
- **`omr_scanner.evaluation.case_plans`**: `DatasetProfile` (Baseline,
  Recognition, Degradation, Batch, Stress, Mixed, Custom), thirteen family
  builders and `plan_dataset`. Mandatory edge cases are emitted first and
  unconditionally; a dataset too small to hold them all takes a spread across
  families rather than a prefix, so twelve sheets are twelve *kinds* of sheet.
- **`omr_scanner.evaluation.synthetic_dataset`** rewritten around the plan:
  rendering at **150 DPI derived from the template's physical page size**
  (A4 → 1240 × 1754 px), PNG and JPEG output, `manifest.json` + `manifest.csv`
  + `dataset_summary.json` beside `images/` and `ground_truth/`, streaming one
  sheet at a time, and `on_progress`/`should_cancel` hooks. `describe_template`
  and `validate_template` say what a template offers before anything is
  written.
- **`omr_scanner.imaging.synthetic`**: horizontal-stroke, vertical-stroke and
  slash mark styles; faint and physically damaged registration markers, a faint
  orientation mark; paper tint, speckle, scanner streaks and edge shadow.
- **`SheetGroundTruth`** now records the tags a sheet was generated to test, the
  marks actually drawn in each identifier and set-code column, whether either is
  deliberately borderline, the duplicate group, and the degradation parameters -
  because the marks are the fact and the expected string is an interpretation of
  them.
- **`omr_scanner.evaluation.benchmark`**: `CategoryMetrics` and
  per-test-case-category reporting, sheet-level and registration accuracy,
  duplicate-identifier metrics kept separate from recognition correctness,
  `grid_verdict` for identifier and set-code judgement including ambiguous
  columns, the `ROLL_AMBIGUITY_MISSED` / `SET_AMBIGUITY_MISSED` /
  `ORIENTATION_ERROR` categories, `BenchmarkRunConfig`, `compare_categories`,
  and the `summary.csv` / `category_metrics.csv` / `run_config.json` outputs.
- **`omr_scanner.evaluation.session`**: `BenchmarkSession` - open a dataset,
  score a set of results, write the report beside the data, and compare with
  the previous run, with no Qt anywhere in it.
- **Tools > Developer / Testing** in the main window: *Generate Synthetic Test
  Dataset* and *Run Recognition Benchmark*.
- **`omr_scanner.gui.devtools`**: the generation dialog, a cancellable
  generation thread reusing `BatchProgressTracker` for its ETA, the progress and
  summary dialogs, and the benchmark results dialog (summary, per-test-case
  table, every disagreement, failing scans - double-click to open one in the
  scan list with its overlay).
- **Benchmark mode in the existing Scan page** rather than a second processing
  window: a banner, the dataset's scans in the ordinary list, and the same
  *Process All* button, settings and worker pool. Scoring happens automatically
  when a run ends.
- CLI: `make_dataset` gained `--families`, `--format`, `--jpeg-quality`,
  `--dpi`, `--describe` and progress output; `benchmark_recognition` gained
  `--categories`, the category table, duplicate reporting and per-category
  baseline comparison.
- Tests: 48 dataset/generator tests, 26 benchmark-harness tests and 20
  pytest-qt developer-tool tests; the `qtguitesting` smoke suite grew to 27
  checks, including generating a dataset from the real template and
  benchmarking it through the Scan page.

**Synthetic results measure regression consistency and controlled edge-case
handling. They do not establish real-world recognition accuracy**, and every
report the tools write says so in the file itself. One finding recorded rather
than tuned away: with the default 0.55 fill threshold, dot-shaped marks measure
a mean fill ratio of 0.16 and read as blank, while strokes and slashes measure
0.51-0.54 and are flagged as uncertain, against 0.93 for a filled bubble.

### Added — Phase 3 large-batch progress

Batch processing is built for examination-scale runs (10,000+ scripts), and
the Scan page now reports on one without changing shape as it grows.

- **`omr_scanner.services.batch_progress`**: `BatchProgressTracker`,
  `ProgressSnapshot`, `JobStatus`, `BatchState` and the shared duration/rate/
  count formatters. Thread-safe, headless, and unit-testable with an injected
  clock - the estimator has 57 tests including a 10,000-job simulation that
  runs in under a second.
- **A progress panel on the Scan page**: a bar driven by *finished* sheets
  (a failed scan advances it, so a batch of damaged files cannot stall it),
  completed/total counts with thousands separators, percentage to one decimal,
  elapsed time on a monotonic clock, a smoothed estimate of the time
  remaining, live throughput, an estimated finishing time, and
  successful/needs-review/failed tallies in words.
- **A smoothed ETA** from an exponential moving average over half-second
  throughput samples, with a warm-up (about ten completed sheets, or a few
  seconds of steady measurement) during which it says `Calculating...` rather
  than extrapolating from one sample. A stall makes the estimate grow rather
  than freeze; cancellation withdraws it; completion sets it to zero.
- **`Preparing batch...`** as a distinct state, so the moments before the
  first sheet do not read as a stalled bar at 0 / 10,000.
- **Throttled repainting**: the tracker counts every completion, while the
  window pulls a snapshot about five times a second. A machine finishing fifty
  sheets a second no longer asks Qt to repaint fifty times a second. Scan-list
  rows are buffered the same way and located through a path index, which turns
  a long batch from quadratic into linear work in the GUI thread.
- **Cancellation that responds immediately**: the button disables itself and
  the panel says `Cancelling batch processing...` before any worker notices;
  no new sheet starts; sheets already inside a worker finish cleanly rather
  than being killed mid-write; everything already read is kept; and the final
  state reports both halves ("6,342 processed · 3,658 not processed").
- **A completion summary**: total duration and average speed, with the bar at
  exactly 100% only when every sheet has reached a terminal state.
- `BatchProgress` gained an `outcome` field, so a progress display can tally
  successes, reviews and failures *as sheets finish* - which on a multicore
  run is earlier than results are released in batch order.

### Changed

- A batch run no longer keeps the per-bubble evidence on results it retains
  for export: on the repository's 100-question sample that is 6.7 KB per sheet
  instead of 61.6 KB, or about **68 MB rather than 631 MB** across ten
  thousand sheets. Nothing the page shows used it - the overlay comes from the
  preview worker's own result - and switching diagnostics on keeps it, because
  the diagnostic images are drawn from it.
- `RecognitionOptions.keep_bubble_measurements=False` now omits the bubble
  records entirely rather than blanking their fields, which is where the
  memory actually is. No decision changes either way.

### Added — Phase 3 architectural hardening

Phase 3 turned into a *replaceable* recognition subsystem, so that Phases 4 and
5 can be built against it now and a future Recognition Engine v2 can replace it
without rewriting them. Details in `docs/recognition_engine.md`.

- **A stable recognition API.**
  `omr_scanner.services.recognition_service.RecognitionEngine` -
  `engine.process(image_path, template) -> ScanResult` - is the single entry
  point; no caller above it needs to know about thresholds, contours or
  homographies. `recognise_scan()` remains supported and delegates to the same
  pipeline.
- **`omr_scanner.services.recognition_models`**: the result vocabulary, split
  out of the engine so a consumer can depend on the *shape* of a result without
  importing the engine that fills it. Adds to `ScanResult`: the engine name and
  version, the template's id/name/format version, a UTC timestamp,
  machine-readable `status_codes`, per-stage `timings` and a `ScanQuality`
  record (marker scores, reprojection error, corrected rotation and skew,
  perspective strength, brightness, contrast, sharpness). `to_dict()` /
  `from_dict()` serialise a result to JSON, refusing a newer schema version
  rather than misreading it.
- **Raw per-bubble measurements on every result.** `BubbleView` now carries
  `mean_darkness`, `contrast`, `paper_level`, the `ink_threshold` it was
  compared against, `sample_pixels`, `usable` and its `rank` within its group -
  so a future recalibration can ask "what would a threshold of 0.6 have
  decided?" arithmetically, without re-reading a single image.
- **`StatusCode`**: `OK`, `LOW_CONFIDENCE`, `BLANK`, `MULTIPLE_MARK`,
  `AMBIGUOUS`, `ALIGNMENT_WARNING`, `ALIGNMENT_FAILED`, `ORIENTATION_FAILED`,
  `MARKER_NOT_FOUND`, `ROLL_UNREADABLE`, `SET_UNREADABLE`, `INVALID_TEMPLATE`,
  `IMAGE_LOAD_ERROR`, `PROCESSING_ERROR` - derived from the values, so they can
  never disagree with the result they describe. A consumer branches on these,
  never on an English message.
- **`omr_scanner.services.recognition_settings`**: `RecognitionOptions` and
  `DiagnosticsOptions` - engine-level options (sampling, preview, what evidence
  to keep, debug output) in one immutable, picklable object. Thresholds stay in
  the template, where they belong.
- **`omr_scanner.services.recognition_diagnostics`**: a headless annotated
  overlay (`render_overlay`) and the staged debug dump per scan - the original,
  the rectified page, the decision overlay, a measurement overlay and the
  result as JSON. Off by default; a write failure costs the diagnostics, never
  the scan; and a test asserts that producing them changes no recognised value.
  Switchable from *File > Settings > Diagnostics* or `--diagnostics`.
- **Headless tools.** `python -m omr_scanner.tools.recognise` reads one scan or
  a folder with no GUI, writing JSON results, overlays or diagnostics, on one
  or many workers. A test proves it: recognition runs in a fresh interpreter
  where no `PySide6` module is ever imported.
- **`omr_scanner.evaluation`**, a QA layer *above* services: the ground-truth
  schema shared by synthetic and real datasets
  (`SheetGroundTruth`, `DatasetManifest`), a reproducible synthetic dataset
  generator, and a benchmark harness.
- **Synthetic dataset generator** (`python -m omr_scanner.tools.make_dataset`):
  renders labelled sheets *from a real template*, with five difficulty profiles
  and controlled defects - mark styles (fill, ring, tick, cross, scribble, dot,
  each with its own coverage, darkness, offset and size), geometry, exposure,
  blur, noise, JPEG artefacts, and structural damage such as a missing marker
  or a cropped page. Ground truth is written beside every image and records the
  defects injected; a seed reproduces a dataset byte for byte.
- **Benchmark harness**
  (`python -m omr_scanner.tools.benchmark_recognition`): scores recognition
  against ground truth, classifies every disagreement (`FALSE_MARK`,
  `FALSE_BLANK`, `WRONG_OPTION`, `MISSED_MULTIPLE_MARK`,
  `FALSE_MULTIPLE_MARK`, `ROLL_ERROR`, `SET_ERROR`, `ALIGNMENT_ERROR`,
  `PROCESSING_FAILURE`), writes `summary.json` and `errors.csv`, compares a run
  against a stored baseline, and offers a fill-threshold sweep that reports
  without changing anything.
- **Stored result fixtures** in `tests/fixtures/recognition/`: eleven scenarios
  a later phase must handle, loadable with no recognition engine present, built
  by `scripts/build_recognition_fixtures.py`.
- **`local_test_data/`**: the documented, git-ignored home for a real
  validation corpus, using the same layout and schema as a synthetic dataset so
  one benchmark command serves both. Nothing is uploaded, ever.
- 227 further tests (1,935 in the repository), covering the result contract,
  the fixtures, the evaluation harness, the engine as a subsystem, the dataset
  generator and the three command line tools.

### Fixed — Phase 3

- `ScanPage` no longer starts a second `PreviewWorker` for a scan already being
  rendered. Finishing a batch re-selects the current row, so a user who also
  clicked that row got two workers, and the late one re-applied the preview -
  resetting a zoom they had just set.
- The Settings dialog no longer reverts other preferences. It returned a whole
  `AppConfig` rebuilt from the snapshot taken when it opened, so accepting it
  discarded anything that had changed meanwhile - a project opened while the
  dialog was up disappeared from the recent list. It now returns only its own
  `ProcessingSettings`, which the main window merges into the current
  configuration.

### Added — Phase 2

- `omr_scanner.gui.template_designer`: the interactive template designer.
  - `page.py` - the workflow page: file actions with dirty tracking, marker
    detection, region creation, undo/redo, keyboard shortcuts, validation.
  - `canvas.py` - zoomable/pannable `QGraphicsView` canvas: wheel zoom, pan,
    an alignment grid overlay, rubber-band region drawing, per-bubble
    fine-tune dots.
  - `items.py` - draggable/resizable region overlays with four visual states
    (normal, auto-detected, manually overridden, missing) and individually
    draggable bubble dots.
  - `state.py` - `DesignerState`: the template plus its undo/redo history plus
    session-only marker detection provenance (never persisted).
  - `history.py` - `SnapshotHistory`, a generic undo/redo stack over immutable
    snapshots.
  - `coordinates.py` - `CoordinateMapper` and `snap`, the one place
    pixel/normalised arithmetic happens.
  - `region_list.py`, `properties_panel.py`, `dialogs.py` - the region list,
    the numeric geometry editor, and one dialog per region kind plus New
    Template and the validation report.
- `omr_scanner.domain.template_authoring`: pure region-generation and
  designer-validation functions - `generate_character_grid_zone`,
  `generate_question_columns` (one zone per printed column),
  `generate_ignored_zone`, `translate_zone`, `resize_zone`,
  `build_blank_template`, `validate_template_for_designer`.
- `omr_scanner.services.marker_detection_service`: the seam that lets the
  designer decode images and run Phase 1's marker detector without the `gui`
  layer ever importing `cv2`/`numpy`. Detection is scored per corner
  independently (never Phase 1's stricter all-or-nothing four-corner
  assignment), so a sheet with three good corners and one damaged one is
  reported accurately rather than rejected outright.
- `OmrTemplate.reference_image`: one additive, optional field recording the
  reference sheet's path relative to the `.omrt` file, so a template can be
  reopened for further editing. Does not bump `format_version`; documents
  written before Phase 2 load unchanged.
- `examples/templates/100_question_4_choice_example.omrt`: a 7-digit student
  ID, A-D question set and 100 questions in 4 columns (474 bubbles total),
  built and validated through the real generator functions, with its
  reference image shipped alongside it.
- 146 new tests (729 total): region generation and validation, coordinate
  conversion, undo/redo, designer state mutations, the marker detection
  service against synthetic sheets, and GUI smoke tests covering the full
  create-detect-draw-adjust-undo-validate-save-reload workflow.
- Set Code regions now support both **enumerated values** (arbitrary
  multi-character tokens - `"10,11,12"`, `"01,02,03"` - never split into
  digits or coerced to numbers) and a **positional code** mode (each code
  position its own bubble column); both were already representable by the
  existing `set_code` field, so this is a dialog-only addition with no schema
  change.
- Question Answer columns are independently positionable: the Questions
  dialog exposes bubble width/height, choice spacing, question row spacing
  and Column Gap as explicit image-pixel fields (defaulting to reproduce the
  original auto-fit geometry exactly), with a live dashed preview on the
  canvas; `QuestionBlockFieldDefinition.group_id` (additive, optional) ties
  sibling columns of one Question Region together.
- **Create Question Column Array** and **Distribute Columns Evenly** toolbar
  actions (`omr_scanner.domain.template_authoring.generate_column_array`,
  `.distribute_columns_evenly`, `.measure_column_gap`): generate a full set of
  calibrated columns from one reference column, or re-space a group's
  intermediate columns evenly between a fixed first and last - each applying
  as one undo step (`DesignerState.apply_zones`).
- Canvas panning via middle-button drag (always) and right-button drag (past
  Qt's own standard drag-distance threshold, leaving a plain right-click free
  for a future context menu), in addition to the existing space+left-drag;
  neither ever reaches a region item, so it cannot be mistaken for selecting
  or moving one.
- `docs/testing/question_layout_manual_test.md`: manual verification steps
  for the above.
- Official OMR Flow branding: the wordmark logo (`omr_scanner.gui.branding`)
  anchored at the bottom of the left navigation sidebar, below the workflow
  step list and horizontally centred - not a dedicated header row, so no
  vertical space is reserved above the page content - a multi-resolution
  application/window icon derived from it (`gui/resources/branding/icon.ico`,
  generated by `scripts/generate_branding_assets.py`), and a small
  developer-credit footer with a clickable link to https://www.sajid.bd
  opened via `QDesktopServices` in the system browser. Purely presentational;
  no template, scan or workflow behaviour changed.

### Changed

- `omr_scanner.gui.pages.base_page.WorkflowPage` gained an `expand: bool`
  constructor flag so a page's body can fill all available vertical space
  instead of shrinking to its content with a trailing spacer - needed for the
  designer's full-size canvas. Default behaviour for every other page is
  unchanged.
- `omr_scanner.gui.pages.catalog.WorkflowPageSpec` gained an explicit
  `implemented` field, decoupling "is this a working page" from "which phase's
  number is shown to the user" - the Template stage keeps `phase=2` for
  documentation purposes while `implemented=True`.
- The Template workflow stage is a real page instead of a placeholder.
- `docs/TEMPLATE_FORMAT.md`, `docs/ARCHITECTURE.md`, `docs/DEVELOPMENT_GUIDE.md`
  updated for the above.
- `pyproject.toml`: the Ruff `pep8-naming` Qt-override allowlist extended to
  cover the mouse/hover/wheel/key/drag event handlers the designer's canvas
  and graphics items implement.

### Fixed

Template Designer correction pass. Root causes and the reasoning behind each
correction are recorded in `docs/development/template_gui_fix_diagnosis.md`.

- **A Question Region changed size when its column count changed.** The drawn
  rectangle was never a container: `generate_question_columns`' explicit-pitch
  branch read only `bounds.x`/`bounds.y` and derived each strip's size from the
  pitch, so the block's outer extent was proportional to the column count.
  `ColumnLayoutMode` now names the two behaviours - `FIT_CONTAINER` (the
  default; the strips tile the user's rectangle exactly, for any column count,
  gap, pitch or bubble size) and `FROM_PITCH` (which `generate_column_array`
  opts into, because "make N more like this calibrated column" is meant to
  extend past it).
- **Resizing a region threw it to the scene's top-left corner.**
  `RegionHandleItem` captured its press rectangle in *item-local* coordinates,
  added a *scene-space* mouse delta to it, and passed the result to
  `set_scene_rect`, which reads scene coordinates - so the first mouse-move set
  the item's position to the drag delta alone. The gesture is now computed
  entirely in scene coordinates, and the constructor enforces the class's
  invariant (`pos()` holds the position, `rect()` holds the size, never both).
  Resize anchoring falls out of the arithmetic with no special cases.
- **Bubble size could not be adjusted, and changing it altered nothing.**
  `RegionHandleItem.paint` drew every preview bubble at a hard-coded 3 px radius
  and `RegionSpec` carried no size at all, so no value a user could type would
  change what was drawn; separately, three of the four bubble region kinds had
  no bubble-sizing control.
- **The Template page spent a sixth of the window's height above the canvas.**
  `WorkflowPage` unconditionally gave every page a word-wrapped summary row and
  24 px margins - right for a placeholder page whose content *is* explanatory
  text, wrong for one whose body is a full-size editor.

### Added

- **Orientation-mark detection inside a user-drawn region.**
  `omr_scanner.imaging.orientation_marker` crops the rectangle, thresholds it on
  its own statistics and scores each dark shape on darkness, solidity, aspect
  ratio, size and position, with dash-shaped defaults rather than the
  registration-square criteria (which reject a 2:1 dash on aspect ratio alone).
  Reached from the designer through the toolbar's **Orientation** action and
  `services.detect_orientation_marker_in_region`. Every reported coordinate is
  in full-image pixels; a mark wholly inside the rectangle is never rejected for
  being inside it. Previously there was no orientation detection in the designer
  at all - `imaging.orientation` answers a different question (*which way up* a
  scan was fed, from four detected corners and a homography) and cannot answer
  this one. Setting `OMRFLOW_ORIENTATION_DEBUG_DIR` writes an annotated overlay
  of the search region, every candidate and each rejection reason.
- **A template-wide bubble radius.** `OmrTemplate.default_bubble_radius` -
  additive and optional, normalised to the page width, no `format_version` bump
  - with `default_bubble_size` deriving the width/height a grid stores from the
  page aspect ratio, so a bubble circular in pixels stays circular. Edited from
  toolbar row 2 in reference-image pixels, with a per-region override in the
  properties panel. A region inherits while its stored size matches what the
  default produces, so the relationship survives save and reload without a new
  schema field. `set_zone_bubble_size` changes only `grid.bubble_size`: every
  bubble centre, every hand-placed override and the parent rectangle are
  preserved exactly.
- `place_grid_in_bounds` - the counterpart to `fit_grid_to_bounds`: positions a
  lattice of a *given* pitch inside a fixed rectangle, rejecting one that does
  not fit rather than silently enlarging the region.
- A "Fit bubble spacing to the region" option in the Question Block dialog (on
  by default), so changing the column count reflows the bubbles across the
  container instead of leaving them at a pitch a different count needed.
- `.claude/skills/qtguitesting/` - a repository-local Claude Code skill for
  OMRFlow's Qt GUI: the testing hierarchy and workflow, a Qt coordinate-system
  reference, ten real-image scenarios, and four scripts
  (`run_gui_smoke_tests.py`, `capture_gui_states.py`, `dump_gui_geometry.py`,
  `compare_gui_images.py`). Documented in `docs/DEVELOPMENT_GUIDE.md`.
- Regression tests for every bug above:
  `tests/unit/test_question_region_container.py`,
  `tests/gui/test_template_designer_region_geometry.py`,
  `tests/gui/test_template_designer_bubble_and_layout.py`,
  `tests/integration/test_orientation_marker_detection.py` (seven synthetic
  scenarios plus six search-rectangle shapes on `examples/ECE-0000.png`), and
  `tests/unit/test_qtguitesting_skill.py`.

### Changed (correction pass)

- The Template toolbar is two rows - file/undo/detection/validation above,
  region tools/bubble radius/zoom/grid below. One row pushed most of the region
  tools into Qt's overflow menu on any window narrower than about 1400 px.
  `TemplateDesignerPage.toolbar_actions()` returns both rows' actions.
- `WorkflowPage` gained `show_summary` and `compact`; the designer passes both,
  keeping the stage description as the title's tooltip. Every other page is
  unchanged.
- `DesignerState.apply_template` replaces the whole document in one history
  entry, so a template-level change that also touches zones (a radius change) is
  one undo step.
- `test-output/` is git-ignored - generated screenshots and geometry dumps, never
  committed baselines.

### Known limitations

- No snap-to-grid while dragging yet (the pure function exists and is tested;
  wiring it into interactive dragging is deferred).
- Distribute is per Question-Region group only (Distribute Columns Evenly);
  no general align/distribute tool for arbitrary multi-selected regions.
- Individual-bubble override reset is per-region, not per-bubble.
- The Question Block dialog exposes one bubble *radius* rather than independent
  width and height, so a deliberately elliptical bubble cannot be authored from
  that dialog. The `.omrt` model still stores the two axes independently and a
  template authored elsewhere round-trips unchanged.
- The designer has been exercised against the repository's real sample sheet
  (`examples/ECE-0000.png`) but has not been used to process a real examination.

---

Phase 1 - OMR geometry and alignment engine. An arbitrary scan of a sheet can
now be normalised into the canonical page its template describes. Bubble
recognition still does not exist; this build must not be used for examination
processing.

### Added

- `omr_scanner.imaging`: the geometric normalisation engine, entry point
  `align_sheet(image, config=...)`.
  - `preprocessing` - validation, grayscale, working-resolution downscale,
    denoising, and Otsu or adaptive thresholding.
  - `marker_detection` - contour measurement (centroid, area ratio, aspect
    ratio, rectangularity, solidity, interior ink), combined shape filtering
    with a named reason per rejection, per-corner scoring and an exhaustive
    one-to-one assignment of candidates to the four page corners.
  - `orientation` - resolves 0/90/180/270 degree page orientation by rectifying
    the orientation mark's expected window out of the scan under each of the
    four hypotheses, after pruning those whose geometry is implausible.
  - `geometry` - point ordering, quadrilateral validation, homography and its
    inverse, as pure functions.
  - `alignment` - the orchestrator, quality metrics and warnings.
  - `diagnostics` - optional detection overlay, rectified-page preview and
    textual summary; inert by construction.
  - `synthetic` - synthetic canonical sheets with interior control points, and a
    seeded distortion engine (rotation, scale, translation, perspective,
    brightness, illumination gradient, blur, noise, JPEG, cropping).
  - `config` - every tunable value, named, documented, validated and defaulted
    in one place.
  - `models` - explicit runtime types for candidates, detections, orientation,
    metrics, diagnostics and the result.
- `omr_scanner.services.alignment_service`: converts an `OmrTemplate` into an
  `AlignmentConfig`, and reads and writes image files (through
  `fromfile`/`imdecode`, so non-ASCII paths work on Windows).
- `omr_scanner.tools`: developer command line utilities `align_image` and
  `make_test_sheet`.
- Six `ImagingError` subclasses, each carrying a stable machine-readable `code`:
  `ImageValidationError`, `MarkerDetectionError`, `InsufficientMarkersError`,
  `AmbiguousMarkerError`, `OrientationDetectionError`,
  `InvalidPageGeometryError`, `AlignmentTransformError`.
- 455 new tests (583 total), including a 40-case synthetic distortion suite
  measured against nine interior control points per case.

### Changed

- `docs/IMAGE_PROCESSING.md` rewritten to describe the implemented engine, its
  measured accuracy and its measured degradation limits.
- `docs/TESTING.md` documents the synthetic generator, the distortion engine,
  the accuracy metric and the tolerances.
- `docs/ARCHITECTURE.md` records the `tools` layer, the expanded error
  hierarchy and the template/imaging seam.
- `tests/unit/test_architecture.py` enforces the layering rules for `tools`.

### Known limitations

- No real-world validation: every accuracy number is synthetic.
- Arbitrary rotation is corrected up to ±15 degrees, plus exact quarter turns.
  Beyond that the corner search regions must be widened.
- A missing registration marker fails the sheet; no corner is ever
  extrapolated.

## [0.1.0.dev0] - 2026-09-15

Phase 0 - architecture and repository foundation. The application starts and
manages projects; no OMR processing exists yet.

### Added

- Packaging (`pyproject.toml`) with pinned tool configuration for pytest, Ruff
  and mypy, and the `omrflow` console entry point.
- Layered package skeleton under `src/omr_scanner`: `domain`, `database`,
  `services`, `gui`, `config`, `utils`, plus documented-but-empty `imaging`,
  `recognition` and `reporting` packages.
- Application exception hierarchy (`omr_scanner.errors`) with separate technical
  and user-facing messages.
- Per-user application configuration (`AppConfig`) with recent-project tracking,
  stored in the platform's standard configuration directory.
- Structured logging: an application log plus a per-project log attached while a
  project is open.
- Project model and service: create, validate, open and close a project
  directory containing `project.json`, `database.sqlite` and the standard
  sub-directories.
- SQLite/SQLAlchemy 2.x foundation with a forward-only migration ledger
  (schema version 1: `schema_migration`, `project_setting`).
- Versioned `.omrt` template document model (page geometry, registration and
  orientation markers, zones, fields, bubble grids, recognition settings) with
  load/save support and an illustrative example in `resources/templates`.
- Minimal PySide6 shell: main window, workflow navigation with eight stages,
  status bar, File and Help menus, and honest "not implemented yet" placeholder
  pages naming the phase that will implement each stage.
- Test suite (128 tests) covering configuration, project lifecycle, database
  initialisation/migration, template validation, GUI startup, and an executable
  check of the architectural layering rules.
- Documentation set: architecture, development guide, data model, template
  format, image-processing plan, testing strategy, user guide and four ADRs.

[Unreleased]: https://github.com/sajidbuet/OMRFlow/compare/v0.1.0-alpha.2...HEAD
[0.1.0-alpha.2]: https://github.com/sajidbuet/OMRFlow/compare/v0.1.0-alpha.1...v0.1.0-alpha.2
[0.1.0-alpha.1]: https://github.com/sajidbuet/OMRFlow/releases/tag/v0.1.0-alpha.1
[0.1.0.dev0]: https://github.com/sajidbuet/OMRFlow/releases/tag/v0.1.0.dev0
