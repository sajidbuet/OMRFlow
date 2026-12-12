# Known Limitations

**For `0.1.0-alpha.2`.** This page is the honest account of what OMRFlow can
be trusted with. It distinguishes five things that are often run together:

| Status | Meaning |
|---|---|
| ✅ **Implemented and tested** | Built, and validated by automated tests |
| 🟡 **Synthetically tested** | Built and tested, but only against data OMRFlow generated itself |
| 🟠 **Not yet qualified** | Built, but a required validation has not been performed |
| 🔴 **Known defect** | Behaves incorrectly, and is known to |
| ⚪ **Planned** | Not built |

A 🟠 is **not a defect**. It means nobody has yet proved the thing works on
real material, which is a different and equally important statement.

---

## The one that matters most

> 🟠 **Real examinations have been processed, but no result has yet been
> independently verified.**
>
> Real cohorts have been through the whole pipeline: a 6,400-sheet real set,
> and the BTCL examination (2,062 scans, two sets, one combined attendance
> workbook) - see [real-data evidence](Development-Roadmap#real-data-evidence).
> What has not happened is a comparison of OMRFlow's stored marks with
> expected results worked out independently.
>
> **Independently verify every generated result before acting on it.** Check
> a sample of sheets by hand against what OMRFlow read, and check a sample of
> computed marks against your own arithmetic.

Closing this is the whole purpose of
[Phase 11B](Development-Roadmap#phase-11b--real-data-qualification--beta-release).

---

## `0.1.1-alpha.0` and later: what is not qualified

Recorded by revised phase 10 (2026-10-07). Each line is a separate evidence
track; none of them follows from another.

| | Track | Status |
|---|---|---|
| 🟠 | **Genuine SMB / network-share intake** | **Not performed; deferred for the `0.1.1` line** by the owner (2026-12-12). Network-share intake is **unsupported**: process scans from local folders. To be revisited if a real 100,000-sheet scanning operation is planned ([procedure](https://github.com/sajidbuet/OMRFlow/blob/main/docs/release/SMB_QUALIFICATION.md)) |
| 🟠 | Real scanning-room qualification (real scanners, operators, paper) | Not performed; not required for this Alpha |
| 🟠 | Scan-quality decision defaults (when a rescan is suggested) | **Unvalidated** against real scanner or paper evidence |
| 🟠 | A fresh 100,000-sheet run on the new session architecture | Not performed; required before the first Beta. The campaign can now run from real scans ([Phase 10](Development-Roadmap#phase-10--the-100000-sheet-acceptance-run-from-real-scans)); the Phase 9 10,189-file campaign is not a substitute |
| 🔴 | Version ordering for a Beta (finding F8) | `numeric_version` sorts `0.1.1-beta.1` *below* `0.1.1-alpha.3` and gives stable `0.1.1` the same four numbers as `0.1.1-alpha.0`. Harmless for this Alpha (it sorts above `0.1.0-alpha.2`); **no Beta may be tagged until fixed** |
| 🟠 | Power loss | Not tested - process termination is not power removal |
| 🟠 | Clean machine (Windows Sandbox) for this build | Not performed - Sandbox is not available on the build machine; the sanitised-environment substitutes passed |
| 🟠 | The installed GUI driven by a person | Not performed - UI Automation walked it; nobody operated it |
| ⚪ | Code signing | None - SmartScreen warns; not required for an Alpha |

### Exam-day evidence collection (`0.1.1-alpha.1`)

- **Tested only.** Automated tests and scripted runs; nobody has used it in a
  real exam yet.
- **The evidence package contains candidate data** (rolls, answers, scores,
  scans). It is meant to be carried by hand to the development team, never
  attached to a public issue. The privacy-safe *Create Diagnostic Bundle* is
  unchanged for ordinary support requests.
- **Size:** *Every sheet* recognition images are three or four full-page PNGs
  per sheet - several gigabytes for a large exam. The default writes images
  only for failed and review sheets.
- **Hand checks are a convenience sample.** Sheets flagged *Verified correct*
  are chosen by the operator, not at random. `SUMMARY.md` reports the
  agreement rate with that caveat; it is not an accuracy measurement.
- The activity log records control names, so a command without one appears by
  its class name. Session-mode runs are recorded as run start and stop; their
  per-batch counts are in the database copy, not the activity log.

### Manual alignment of folded sheets (`0.1.1-alpha.2`)

- **Tested only.** Automated GUI runs on 6,400 real scanned sheets (11 of 16
  registration failures recovered); no operator has used it in a real exam.
  A manually aligned sheet stays flagged as an alignment warning so that a
  person checks its values.
- A sheet printed **without** corner markers cannot be aligned by hand and
  needs a rescan.
- The Resolve queue lists 500 rows at a time in the chosen order and says so;
  narrow it with *Type* or search to reach the rest.

---

## By area

### Project and configuration

| | Area |
|---|---|
| ✅ | Create, open, close, reopen and validate a project |
| ✅ | Refusing damaged or incompatible projects with a readable message |
| ✅ | Examination name and question-paper sets (*examination sets, Part 1*) |
| ✅ | A second OMRFlow process cannot open a project this one has open |
| 🟠 | Opening a project created by an *earlier released version* — there has not yet been an earlier release |

### Template design

| | Area |
|---|---|
| ✅ | Registration markers, orientation mark, region drawing, bubble grids, per-bubble adjustment, undo/redo, validation, save and reload |
| 🟡 | Templates for sheet layouts other than the bundled example. The designer is general, but only a few layouts have been exercised |

### Recognition

| | Area |
|---|---|
| ✅ | Registration, orientation detection, coordinate mapping, roll/ID, set code, answer blocks |
| ✅ | Blank and multiple marks reported explicitly rather than resolved silently |
| ✅ | Identical results on any number of CPU cores |
| 🟡 | Accuracy on real scanner output. Measured against synthetic sheets with deliberate degradations, not against paper |
| 🟠 | Behaviour across scanner makes, resolutions and paper stocks |

### Batch processing

| | Area |
|---|---|
| ✅ | Multicore processing, progress reporting, cancellation |
| ✅ | Durable batches: an interrupted run resumes without reprocessing completed sheets |
| ✅ | Worker processes die with the coordinator (no orphans) |
| 🟠 | **The 100,000-sheet qualification campaign has not been run.** The harness is complete and validated at 250–2,000 sheets, including real forced kills, a real orchestrator crash and recovery. The full-scale run — roughly a day of machine time — has not been executed |
| 🟠 | **Continuous multi-scanner scanning (in development, `0.1.1`)** — automated GUI tests, scripted local runs and a headless synthetic qualification campaign (three simulated scanners, 10,189 files, real process kills: `QUALIFIED`, merged into `main`). Revised phase 10 ran the same continuous engine **inside the installed `0.1.1-alpha.0` candidate** on two local folders (about 250 files, real kills) and checked the installed GUI after a kill. Not used by an operator; **not tested on a network share** (SMB qualification not performed - no second machine was available), with a real scanner, or through a power loss. The quality policy that suggests rescans and the registration-failure warning are uncalibrated defaults |
| 🟠 | **Network-share (UNC) sources are unqualified.** The network stability defaults (quiet 15 s, poll 30 s) have never been measured on a real share; the SMB qualification that would settle them is prepared ([procedure](https://github.com/sajidbuet/OMRFlow/blob/main/docs/release/SMB_QUALIFICATION.md)) but has not been run. Keep the project itself on a local disk |
| 🟠 | After a scan session is closed, *Project Health* still warns about identification conflicts of rejected-and-replaced sheets and about reconciliation exceptions that were already decided (e.g. a dismissed unknown ID) or were recorded against attendance lists that were later replaced - it counts the project's history, not the closed session's effective state. Warnings only; closing and Final Export are not affected |
| 🟠 | While continuous scanning writes heavily, a review action can pause the window for up to about a second (SQLite rollback-journal waits; measured worst ≈ 1.2 s at 10,000 sheets in tests). Switching Resolve views on a 10,000-sheet session can take 0.5–3 s |
| 🟠 | At 200 % interface zoom on a 1366×768 window the session panel's *Finish Scan Session…* is reached by scrolling the page (or *Session → Close Session*) |

### Review and resolution

| | Area |
|---|---|
| ✅ | Conflict queue, side-by-side original/corrected/zoomed views, append-only audit of every decision |
| ✅ | A correction cannot be saved without a named reviewer and a reason |

### Attendance and reconciliation

| | Area |
|---|---|
| ✅ | Importing a candidate list from CSV or Excel, including a header row below a title |
| ✅ | Detecting unknown, duplicate and missing scripts, and absentees with a script |
| 🟡 | **Per-set attendance** (*examination sets, Part 2*). Implemented and tested — with synthetic rosters only |
| 🟠 | Real attendance workbooks. Institutional workbooks vary in ways synthetic ones do not: merged cells, multiple header rows, trailing totals, unexpected columns |
| 🟡 | **Investigating an exception from the scan** - original scan, full Student ID / set-code correction through the review ledger, suggested scripts and candidates. Implemented and tested with synthetic scans; not yet used by an operator on real sheets |
| 🟡 | **Set-scoped reconciliation.** A set reconciles only the scripts whose effective set code is its own; another set's scripts are outside it, and a script whose set code is unresolved or names no defined set is counted and raised on the Resolve stage (`Set code not a defined set`). Tested with synthetic batches of three sets |
| 🟡 | **Student-ID suggestions** use a conservative edit distance (one wrong, missing or extra digit; up to two wrong digits at the same length; unread positions match anything), with ties shown as ties. Tested on synthetic IDs only |
| 🟡 | **Reject & Rescan.** An unusable scan is rejected on the Resolve stage, stops counting everywhere at once, and is replaced only by a rescan an operator explicitly confirms; superseded images can be quarantined or deleted by *Purge Rejects*, which never touches a file outside the project's own scan folders. Tested with synthetic and rendered scans and a scripted run of the real window; not yet used by an operator on real damaged sheets |
| 🟡 | **Reject & Rescan follow-up.** A rescan read in any batch of the project can be confirmed (it then counts once, in the original's batch); a sheet with no conflict can be rejected from Resolve's *All processed sheets* view; Undo Reject and removing a replacement link bring duplicate-ID records back. Tested with synthetic and rendered scans and a scripted run of the real window; not yet used by an operator |
| 🟠 | A quarantined image can be restored only by hand, and an original whose image was quarantined or purged cannot be un-rejected |
| 🟠 | Final export of a set with an outstanding rescan is blocked unless an operator acknowledges **Export incomplete results**; the workbook is then marked INCOMPLETE and the acknowledgement audited |
| 🟠 | The Resolve stage's own dividers are not remembered between sessions (the Attendance stage's is) |

### Answer keys and scoring

| | Area |
|---|---|
| ✅ | Manual entry, recognition from a solution sheet, revisions, verification before use |
| ✅ | Independent keys per set; questions markable as defective |
| ✅ | Marks for correct/incorrect/blank, negative marking, standard competition ranking |
| ✅ | Recalculation after a key change, a scoring change or a resolved conflict |

### Results and reports

| | Area |
|---|---|
| ✅ | Roll-wise workbook built on the set's own attendance workbook, preserving its formatting and logo |
| ✅ | Merit-wise sheet with absentees removed and the rest ordered by result |
| ✅ | Summary, Answer Key and Processing Log sheets; Excel rank formulas |
| 🟡 | **Set-aware reporting** (*examination sets, Part 2*). Synthetic testing only |
| 🟠 | Real institutional result templates |
| 🟠 | Report generation at stress scale. The stress dataset has no roster, answer key or result template, and inventing them would measure a fabricated scenario |
| ⚪ | PDF export requires **LibreOffice** installed separately. Without it the XLSX is still generated |

### Interface

| | Area |
|---|---|
| ✅ | Nine-stage navigation, responsive down to a 720-pixel window, keyboard accessible with visible focus |
| ✅ | Text contrast verified against WCAG AA; no state carried by colour alone |
| 🟠 | **Results, Resolve and Attendance tables are not lazily loaded.** The backend has been verified against 100,000 rows; those three *displays* have not been optimised for it and may be slow with a very large cohort. The Scan table *is* lazy |
| 🟠 | Screen-reader testing. Accessible names and descriptions are set throughout, but no screen reader has been used to work through the application |
| ⚪ | No dark theme |
| ⚪ | English only |

### Packaging and installation

| | Area |
|---|---|
| ✅ | Windows installer; install, launch and uninstall verified, with user data preserved |
| ✅ | No Python needed on the target machine |
| 🟠 | **Clean-machine installation verified for `0.1.0-alpha.1`, not re-run for `0.1.0-alpha.2`.** On a pristine Windows 11 image with no Python, Qt or build tools: checksum verified there, per-user install with no elevation, first launch with no missing DLL or Qt plugin, clean exit, uninstall with user data intact, and reinstall — 56 checks, none failed. That record describes the previous build. [Full record](https://github.com/sajidbuet/OMRFlow/blob/main/docs/release/validation/0.1.0-alpha.1-clean-machine.md) |
| 🟡 | **The installed build's recognition, reporting and worker pool are exercised headlessly, not by a person.** Revised phase 10 ran the continuous engine, the frozen recognition workers, attendance, scoring and report generation inside the installed `0.1.1-alpha.0` candidate (real kills, results compared with an independent reference), and walked the installed GUI's nine stages through UI Automation on upgraded projects. **Nobody has driven the installed GUI through *Create Project* → recognition → a generated report by hand**, and the clean-machine (Windows Sandbox) run was not repeated for this build - Sandbox is not available on the build machine. The steps are in [the procedure](https://github.com/sajidbuet/OMRFlow/blob/main/docs/release/CLEAN_MACHINE_TEST.md) |
| 🟢 | **Windows 10: installs.** Reported by the owner for `0.1.1-alpha.3` on a lab PC (2026-12-12). Development and automated testing are on Windows 11; Windows 10 1809 is the floor the bundled runtime supports |
| ⚪ | **The installer is unsigned** (no certificate yet), so SmartScreen warns, and antivirus products have flagged earlier installers (AVG reported). From `0.1.1-alpha.0` the release build compiles its own PyInstaller bootloader and the workflow signs with Jsign as soon as a certificate is configured - see [Installation](Installation.md) |
| ⚪ | Windows only. No macOS or Linux package |
| ⚪ | 64-bit only |

### Upgrades

| | Area |
|---|---|
| ✅ | Database migrations are append-only and refuse to open a newer schema |
| 🟡 | **`v0.1.0-alpha.2` → `0.1.1-alpha.0` is tested once, on one machine:** the `0.1.1-alpha.0` candidate installed in place over the released `v0.1.0-alpha.2`, and a project written by `v0.1.0-alpha.2` migrated (schema 9 → 17) with every stored value kept; the committed schema-12 fixtures likewise. The `0.1.0-alpha.1` → `0.1.0-alpha.2` upgrade has not been exercised. See [Upgrade Compatibility](Upgrade-Compatibility) |
| 🟠 | **Opening a project in `0.1.1-alpha.0` is one-way, and the automatic backup is not enough to go back.** The database is migrated (backed up first) *and* `project.json` gains a key the released `v0.1.0-alpha.2` rejects - it then refuses the project as *"not valid"*, even read-only, and even after the database backup is restored. **Copy the whole project folder before opening it in `0.1.1-alpha.0`** if you may need the older build |
| ⚪ | Installing `0.1.1-alpha.0` over `v0.1.0-alpha.2` leaves three runtime DLLs the old build shipped (`libcrypto-3`, `libssl-3`, `libffi-8`) in the installation folder; unused by `0.1.1-alpha.0`, removed by its uninstaller |

---

## Examination sets: the exact status

The examination-sets enhancement runs across several phases and its two
parts are at different maturities. Stated precisely because this is the most
likely thing to be misread:

### Part 1 — Project configuration · ✅ Implemented and tested

An examination name, and a variable number of persistent, uniquely
identified sets each with an operator-visible code and a description.
Covered by 116 automated tests plus an end-to-end GUI check.

### Part 2 — Per-set attendance and set-aware reporting · 🟡 Synthetically tested

One attendance workbook per set; that workbook becoming the set's result
template; a roll-wise result built on it; and a merit-wise sheet derived from
the completed roll-wise sheet. Implemented and covered by automated tests.

**Remaining:** validation with at least one representative real attendance
workbook and one real scanned cohort. Until that is done, treat set-specific
attendance and reporting as the least proven part of OMRFlow.

---

## Known defects

🔴 **None currently known.**

This is a statement about knowledge, not about correctness: it means no
incorrect behaviour has been identified and left unfixed. Given that real-data
qualification is incomplete, the absence of known defects should not be read
as evidence that there are none.

Found one? [Report it](https://github.com/sajidbuet/OMRFlow/issues/new/choose).

---

## Not features, by design

These are deliberate and are not planned to change:

- **No telemetry and no network access.** OMRFlow makes no requests during
  examination processing and uploads nothing, ever.
- **No cloud storage or sync.** A project is a folder on your disk.
- **No automatic repair.** The health check reports problems and does not
  silently fix them, because a silent fix to examination data is
  indistinguishable from data loss.
- **No "resolve this for me" for ambiguous marks.** A mark OMRFlow cannot
  read confidently goes to a person. Guessing would be faster and wrong.
