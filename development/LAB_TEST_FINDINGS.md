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
