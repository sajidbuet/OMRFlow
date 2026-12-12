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

## R2 · Results: "click and drag zooms the sheet" — Open (needs confirmation)

- `53f490c` made the mouse wheel and touchpad scroll the sheet, and moved zoom
  to Ctrl+wheel or a pinch. This fixed the most likely cause.
- A real mouse drag already panned before that change, so the original
  report was never reproduced.
- **To do:** confirm with the operator whether the original report was from a
  mouse or a touchpad. If dragging still zooms, test that exact device.

---

## R3 · Developer tools: Generate Dataset dialog height at 768 px — Open (investigate)

- One full-suite run failed the test that checks this dialog fits a 768 px-high
  screen.
- The next run passed that test. The cause has not been investigated; it may
  depend on timing or fonts.
- **To do:** reproduce the failure, and make the dialog fit with a scroll area
  or a smaller minimum height.
