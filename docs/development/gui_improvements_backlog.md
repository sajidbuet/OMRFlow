# GUI improvements backlog

The results are being published with the GUI as it stands (from commit `58b9b53`).
GUI suggestions made since then go here instead of into the code. The next
improvements run implements **every open item**, ticks it off and records it in
`CHANGELOG.md`.

Status key: **Open** · **Done (commit)** · **Dropped (reason)**

---

## R1 · Reports: the "Validate" button is unclear — Done (feature/gui-improvements)

**What it does today** (`src/omr_scanner/gui/reports/page.py`, `validate_selected`):

- It runs the **final-export readiness check** for the selected set: roster,
  template, answer key, session closed, stale results, rescans, deferrals and so on.
- It shows the result in a pop-up: either "Ready to export" or
  "Cannot export Set X — N issue(s) require attention" with up to 20 issues.
- It changes nothing and writes nothing.

**Why it is not intuitive:**

1. **The name and position suggest the template is being checked.** It sits
   next to *Select Template...*, and its object name is
   `validateTemplateButton`. In fact it checks whether the whole set can be
   exported.
2. **It repeats information already on screen.** The right-hand *Issue* table
   already shows the same readiness list (`_show_detail` calls the same
   `_readiness_for(..., for_final_export=True)`). The button only copies that
   list into a pop-up.
3. **The pop-up and the table disagree when there are only warnings.**
   `is_ready` ignores warnings, so the pop-up says "no outstanding issues"
   while the table still lists the warnings. When something does block
   export, the count "N issue(s) require attention" includes the warnings as
   well.
4. **The Issue table doesn't show which issues block.** Blocking and warning
   rows look the same; only the tooltip on a warning row says
   "Warning only - does not block export".

**Found while fixing it:** clicking a set in the table did not refresh the
right-hand panel (only a table reload did), so it kept saying "Select a set to
see its readiness" - which is why Validate looked necessary. Fixed too.

**Proposed change:**

- **Remove the Validate button.** Make the right-hand panel the readiness
  check:
  - a heading such as **"Ready for final export"** (green) or
    **"Blocked: N issue(s) (M warning(s))"** (red);
  - a *Severity* column (Blocks export / Warning) in the Issue table, with
    blocking rows first;
  - where possible, a link from each issue to the stage that fixes it
    (Resolve, Attendance, Answer Key, Scan), as the Results summary already
    does for rescans.
- If a button is kept, rename it **"Check Export Readiness"**, move it next
  to the Generate buttons, rename the object to `checkReadinessButton`, and
  make it select or refresh the panel rather than open a pop-up.
- In the Set table, add or reword a *Status* column ("Ready" /
  "Blocked: 3" / "Warnings: 1") so every set's readiness can be seen without
  selecting it.
- Tests to update: anything that uses `validateTemplateButton` or
  `validate_selected`. Add tests for the severity column and the
  warnings-only heading.
- Docs to update: `docs/reporting.md`, `docs/USER_GUIDE.md`, the wiki pages
  and the ASCII diagram at the top of `reports/page.py`.

---

## R2 · Results: "click and drag zooms the sheet" — Done (53f490c)

- `53f490c` made the wheel and touchpad scroll the sheet, and moved zoom to
  Ctrl+wheel or a pinch.
- Confirmed resolved by the operator on 2026-12-12.

---

## R3 · Developer tools: Generate Dataset dialog height at 768 px — Done (feature/gui-improvements)

- **Cause:** the test, not the dialog. This PC has a second monitor at
  125% scaling (1536x816 logical). The test's dialog has no parent, so it
  could open on that monitor. Qt then rescaled it from 1366x768 to 1708x842,
  and the height check failed. Whether it failed depended on where the
  window opened.
- **Product checked:** opened from a window on either monitor, the dialog fits
  (760x720 on the 100% screen, 760x693 on the 125% one).
- **Fix:** the test places the dialog on the primary screen before showing
  it. It now passes on both the `windows` and `offscreen` platforms.

---

## R4 · Results: stamp absent candidates — Done (feature/gui-improvements)

- Requested on 2026-12-12: show "ABSENT" in large theme-red letters
  (`Color.STATUS_ERROR`, #AC1F24) on the Questions and Marked sheet views of an
  absent candidate.
- Done with `gui/widgets/stamp_overlay.py`. The stamp sits over the view's
  viewport, follows the interface zoom and lets mouse clicks through.

---

## R5 · Two window-size tests fail when run alone — Open (investigate)

- `tests/gui/test_ui_zoom.py::TestEFitting::test_the_window_can_still_fit_a_small_display[200]`
- `tests/gui/test_results_marked_sheet.py::TestTheLargerWindow::test_double_click_pops_the_sheet_out`
  (the larger window's viewport came out 542 px wide; the docked one was 872 px)
- Both fail on `main` (5532c5e) and on this branch, run on their own with the
  offscreen platform on 2026-12-12. Both passed in the full GUI run on
  2026-12-11.
- Likely depends on test order or the environment. Not caused by R1–R4.
- **To do:** reproduce in a full run, then fix either the test's sizing
  assumptions or the windows themselves.

- **Also:** `test_attendance_investigation.py::TestTheDividerIsRemembered::
  test_moving_the_divider_is_saved_and_restored_by_the_window` fails the same
  way (0.52 saved, 0.45 expected), already at 30549d1 - before the R8
  Attendance changes. Same family: the offscreen window's size.

## R7 · Reports: "No common candidate list" while one is imported — Done (feature/gui-improvements)

- Reported 2026-12-12. The list was read only when the project opened; it is
  now re-read on every refresh. Commit 30549d1.

## R8 · Attendance: expel hard to find; no expelled count — Done (feature/gui-improvements)

- Reported 2026-12-12 (urgent). *Mark Expelled...* now sits beside the search box;
  an *Expelled* chip beside *Rejected* counts expelled students and lists
  them when clicked.

---

## R6 · A recognition worker that dies takes the whole batch down — Open

- **Seen:** 2026-12-12, first 1,000-sheet real-scan trial of the Phase 10
  campaign. Another program had used up the Windows commit limit
  (34.7 of 41.6 GB). Workers then failed even 3–8 MB allocations, one worker
  process ended, and `concurrent.futures.process.BrokenProcessPool` was
  raised out of `parallel_batch._recognise_batch_in_parallel`. The
  coordinator exited with 569 of 1,000 sheets still pending.
- **Why it matters:** the same path runs a batch from the Scan stage. One
  worker lost to memory pressure, or killed by antivirus, ends the whole
  batch. It should instead mark that worker's sheet *failed* (or retry it
  once), rebuild the pool and continue.
- Nothing committed was lost (the restart recovered cleanly); the problem is
  availability, not correctness.
- **Not a GUI change.** It is listed here so it is not lost, and belongs
  with the pipeline hardening.

## Phase 10 real-scan smoke trial (2026-12-12) — for the record

- 1,000 sheets per run, 8 workers, BTCL scans: R0, K01, K25, K50 and K75
  passed all 15 assertions.
- K99 failed only `previously_completed_jobs_rescheduled_for_recognition`.
  At 1,000 sheets, 99% leaves 10 sheets, and the run finished before the
  5-second sampler saw the checkpoint, so the restart had nothing to submit.
  The harness rightly refuses that as a vacuous pass. At 100,000 sheets, 99%
  leaves 1,000 sheets (about a minute of work).
