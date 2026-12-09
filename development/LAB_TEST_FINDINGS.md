# Lab-PC test findings

Problems found while testing the installed `0.1.1-alpha.2` build ("rc2") on
the lab PCs, and the fix planned or made for each. Raw evidence (logs,
screenshots) is kept outside the repository in `F:\Github\OMRFlow-Debug`.

Status values: **open** (reported, not yet investigated) · **planned** (cause
known, fix agreed) · **fixed** (committed on `main`, not yet in an installer) ·
**verified** (confirmed on a lab PC with a new build).

| # | Area | Problem | Cause | Fix | Status |
|---|------|---------|-------|-----|--------|
| 1 | Template Designer | Save / Save As fails with an error dialog: `ValueError: path is on mount 'E:', start on mount 'D:'` (repeated 11:35-11:46 on 2026-12-09; once with `C:`) | The template stores its reference scan relative to the template's folder; Windows has no relative path between drives (scan on a USB stick at `E:`, project on `D:`) | Fall back to the image's absolute path when no relative path exists; same-drive saves stay relative. Regression test added. Commit `c6118fd` | fixed |
| 2 | Recognition (registration) | Zones did not fit the printed form on `sheet_0a95e1d43961`, `sheet_0b640ec03c0c`, `sheet_0bbecb97dd8f` (`G:\H_dataset\unique`); reported on the lab PC as "completely off" | All four corner markers are found correctly and the orientation is right, but on these sheets the form is printed **offset from the corner markers**: 0.25-0.37 of a bubble pitch upward at the top of the form, decreasing to 0.05-0.15 at the bottom, plus 0.1-0.2 to the left. A normal sheet (`sheet_00041e5ce692`) is within about 0.1. Registration uses only the four corners, so this offset goes straight into every zone. Probably a different print run. | Refine registration from the printed form itself: the engine already measures this displacement at 33 printed sites per sheet (`imaging/page_geometry.py`, used today only for the scan-quality verdict); fit the page transform to those sites, not just the four corners, and re-read **only sheets whose measured displacement is above about 0.15 of a pitch** (about 4% of sheets), so a normal sheet costs no extra time. Implemented: recognition engine 1.1 (`imaging/alignment.py` `reregister_to_print`, `services/recognition_service.py`). | fixed |
| 3 | Resolve | No way to see the detected orientation and alignment markers on the Resolve screen | Resolve has a **Markers** checkbox (above the preview, at the right of the tab bar, off by default) showing the detected and expected markers on the straightened page, but it is easy to miss. The detected orientation (which way up the sheet was scanned) is not shown anywhere. | Show the detected orientation and markers on the *Original scan* tab (as scanned, before straightening), and make the Markers option more visible. Implemented: **Show markers** (bold) draws the detected markers, orientation mark and the template's bubbles projected through the markers on the original scan; the note says which way up the sheet was read. Commit `991148f` | fixed |
| 4 | Resolve | No way to adjust the alignment markers of a sheet that registered but fits badly | *Fix alignment* exists only for sheets whose registration failed | Let the operator drag the four markers (or nudge the fitted page) on any sheet, preview the fitted zones live, then approve and re-read - recorded in the audit log like *Fix alignment*. Implemented: **Adjust alignment...** on any sheet starts from the detected markers; moving one redraws the projected bubbles live; approval re-reads exactly with those markers. Commit `991148f` | fixed |

## Details

### 1. Template save fails when the reference scan is on another drive

- **Evidence:** `F:\Github\OMRFlow-Debug\project.log.txt`, `project.log2.txt`
  (projects `Test Run - OMR - 20261209` and `Test2`); traceback ends in
  `gui/template_designer/page.py` `_save_to` -> `ntpath.relpath`.
- **Workaround until a new build:** copy the reference scan onto the same
  drive as the project (preferably the project's `templates` folder), reopen
  it in the designer and save.
- **Still to do:** verify on the lab PC with the next build. If the scan stays
  on removable media and the media is removed, the template opens without its
  background image - consider copying the reference scan into the project on
  save (decide when reviewing this list).

### 2. Zones offset on three sheets that registered without errors

- **Evidence:** recognition run on this computer with
  `G:\Teletalk-Test-Project\Teletalk\templates\Teletalk2.omrt` (the lab PC's
  own template from project `Test2` was not available). All three register,
  all four markers have a score of 0.91-0.95, and the corner fit error is
  below 0.001 px. The per-site displacements below come from the same probe
  the engine uses for its scan-quality verdict:

  | Sheet | Roll-number grid (dy) | Q81-100 column, top to bottom (dy) |
  |---|---|---|
  | `sheet_00041e5ce692` (normal) | +0.03 to -0.07 | -0.13 to -0.14 |
  | `sheet_0a95e1d43961` | -0.25 to -0.37 | -0.36 to -0.23 |
  | `sheet_0bbecb97dd8f` | -0.24 to -0.36 | -0.35 to -0.15 |
  | `sheet_0b640ec03c0c` (scanned upside down) | -0.22 to -0.37 | -0.38 to -0.16 |

  Units are fractions of the bubble pitch; negative means the printing is
  higher on the page than the template expects.
- **Effect with Teletalk2:** `0a95` and `0bbe` still read their roll numbers;
  `0b640` gives `1400?798` and is marked `SCAN_QUALITY_UNUSABLE`. The circles
  sit visibly high in the right-hand columns. On the lab PC's template, which
  was drawn on a different reference scan, the same offset adds to that
  template's own error, which would explain "completely off". **Not
  confirmed:** we need that template (`D:\00. OMR\OMR Test Project\Test2\Test2\templates\*.omrt`)
  to reproduce it.
- **How many sheets (survey of all 6,400, 2026-12-09):** 6,384 registered, 16
  did not. Measured at the roll-number grid, the sheets fall into two separate
  groups with almost nothing in between:
  - 6,145 sheets: offset between -0.15 and +0.10 of a bubble pitch (normal);
  - **239 sheets (3.7%): offset between -0.25 and -0.42** (the three reported
    sheets are in this group). Only 2 sheets fall between the groups.

  The offset hurts reading: the student ID was not read cleanly on 49 of the
  239 (20.5%), against 37 of the 6,145 normal sheets (0.6%). The scan-quality
  verdict was *review* or *unusable* for 30 of the 239, against 1 normal
  sheet. Per-sheet data: `F:\Github\OMRFlow-Debug\offset_survey_teletalk2.csv`
  (script `offset_survey.py` next to it).
- **When to run the refinement (not on every sheet):** the displacement probe
  already runs during recognition for the scan-quality verdict, so deciding
  costs nothing extra (median 0.019 s against 0.459 s for recognition, under
  full parallel load). Re-fit and re-read only when the probe's median
  displacement is above about 0.15 of a pitch: about 240 sheets (4%) here.
  Triggering only on "student ID not read" would catch 49 of the 239 and leave
  190 sheets whose answers are read from zones that are 0.3 of a pitch off.
- **Still to do:** obtain the lab template; build the refinement; check on the
  full set that the 6,145 normal sheets read exactly as before and that the
  239 offset sheets improve.
- **Result of the fix (A/B over all 6,400 sheets, Teletalk2, 2026-12-09):**
  - 278 sheets re-registered (threshold 0.15); their median offset after is
    0.03, maximum 0.09. Two sheets at exactly 0.15 were tried and discarded
    (not enough gain).
  - The 6,122 sheets not re-registered read **identically** (roll, set, all
    answers).
  - On the 278: roll number read cleanly 226 -> 276 (no previously clean roll
    changed); scan quality *unusable* 24 -> 0, *review* 7 -> 1; 989 answers
    went from *uncertain* to *resolved*; 15 answers became *multiple*. Those
    checked are real double marks the offset zones missed (e.g.
    `sheet_0bbecb97dd8f` Q21: c half-filled, d filled).
  - About 1,900 empty answers on those sheets went from *blank* to
    *uncertain*. After the fix their status mix (79.8% resolved, 8.7% blank,
    11.3% uncertain) matches normal sheets (80.0 / 9.9 / 9.9): the offset
    zones sat partly on bare paper and called empty questions confidently
    blank. The ~10% *uncertain* on empty questions is a property of the
    template's thresholds on every sheet, not of this fix. It may be worth
    its own look.
  - Processing time: median 0.47 s per sheet either way (24 workers); total
    unchanged, because the scan-quality check now reuses the probe measured
    for the decision instead of probing the page twice.
  - Remaining unclean rolls among the 278: `sheet_821ea9a27004` (`14007_11`,
    incomplete) and `sheet_e241ac3f9d18` (`?4004252`, multiple), not yet
    examined.
