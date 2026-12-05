# OMRFlow 0.1.1-alpha.2

**Release status: Alpha**

> ⚠️ OMRFlow is currently undergoing real examination-data qualification.
> **Generated results should be independently verified before operational
> use.** See [Known Limitations](https://github.com/sajidbuet/OMRFlow/blob/main/docs/wiki/Known-Limitations.md).

`0.1.1-alpha.2` comes from driving the whole application - Scan, Attendance
and Resolve - on **6,400 real scanned sheets** with one attendance file per
set. It adds **manual alignment of folded sheets** in Resolve, a few review
conveniences, and removes the freezes that a cohort of that size caused.

Everything in the
[`0.1.1-alpha.1` notes](https://github.com/sajidbuet/OMRFlow/releases/tag/v0.1.1-alpha.1)
still applies, including network-share/SMB intake being **not supported** and
the unsigned installer.

## Highlights

- **Fix alignment** (Resolve > *Original scan* tab) for a folded or damaged
  sheet that failed registration:
  - **Estimate 4th marker** finds the visible corner markers, completes a
    missing fourth from the other three and suggests which edge is the top;
  - or choose the top edge and click the four markers yourself, in any order
    (click near a marker to move it);
  - **Approve & re-read** reads the sheet with those markers. Its answers
    count, it stays flagged as *manually aligned*, and the approval is
    recorded in the audit log under the operator's name.

  In the 6,400-sheet test set, 11 of 16 registration failures were recovered
  this way; the other 5 were printed without corner markers and need a rescan.
- **Sort the Resolve queue by Student ID**, and right-click a row to copy the
  file name or path, or show the file in Explorer.
- **Markers** and **All marks** overlay toggles in the Resolve and Scan
  previews.

## Faster on large cohorts (measured on 6,400 sheets)

| | Before | Now |
|---|---|---|
| Opening the project | 31 s frozen | 8 s |
| Add Folder | 7 s frozen | 0.3 s |
| Process All, window pause while the batch is registered | 6.9 s | 0.6 s |
| Process All, pauses during the run | up to 0.3 s, repeatedly | none measured over 0.1 s |
| Attendance import, window time per set | ~1.5 s (5-12 s on the first set) | ~0.2 s |

Stages that are not on screen now catch up when you open them instead of
rebuilding after every import, rejection or finished run.

## Fixed

- **"Reconciliation failed: DatabaseError"** when several sheets' roll numbers
  could not be read. The log now records the database cause (never candidate
  values).
- Resolve could show one sheet's image under another sheet's conflict if you
  moved to the next row just as a sheet finished loading.
- In a new project, Resolve stayed empty after the first Process All until the
  project was reopened.
- The Results dashboard could crash the application when a chart was rebuilt
  under the mouse pointer.
- The Resolve queue lists 500 rows at a time and now says so when there are
  more - sorted by Student ID, sheets with no ID were silently past the end.

## Not yet qualified, and said plainly

- Manual alignment is tested by automated runs on real scans only; no operator
  has used it in a real exam. A manually aligned sheet stays flagged so that
  it is checked by a person.
- Sheets printed without corner markers cannot be aligned by hand.
- All `0.1.1-alpha.1` limitations remain (no real scanning-room
  qualification, unvalidated scan-quality defaults, SMB unsupported, unsigned
  installer).

## Installation

Download `OMRFlow-0.1.1-alpha.2-Setup-x64.exe` below and run it. Windows 10
1809 or newer, 64-bit; built and tested on Windows 11 only. Install over
`0.1.1-alpha.1` directly: there is no database migration. Opening a project
used with this version in `0.1.1-alpha.1` again has not been tested.

> The installer is **unsigned**, so SmartScreen warns about an unknown
> publisher and some antivirus products (AVG was reported) have flagged
> earlier OMRFlow installers. Verify the checksum below before running it.

## SHA-256 Verification

```powershell
certutil -hashfile OMRFlow-0.1.1-alpha.2-Setup-x64.exe SHA256
```

Expected SHA-256 (also in `SHA256SUMS.txt`):

```text
4186775dc7b8218d58b1790167435345bec0bc7a9fea2ed0bfc6ad5c2befe517
```

If they differ, **do not install it** - download it again.

## Reporting problems

[Open an issue](https://github.com/sajidbuet/OMRFlow/issues/new/choose) - but
**never attach an evidence package, candidate data or scans** to a public
issue. Security or privacy problems go through
[SECURITY.md](https://github.com/sajidbuet/OMRFlow/blob/main/SECURITY.md).

**Full changelog:**
[CHANGELOG.md](https://github.com/sajidbuet/OMRFlow/blob/main/CHANGELOG.md)
