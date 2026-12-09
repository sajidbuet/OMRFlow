# OMRFlow 0.1.1-alpha.3

**Release status: Alpha**

> ⚠️ OMRFlow is currently undergoing real examination-data qualification.
> **Generated results should be independently verified before operational
> use.** See [Known Limitations](https://github.com/sajidbuet/OMRFlow/blob/main/docs/wiki/Known-Limitations.md).

`0.1.1-alpha.3` comes from lab testing of `0.1.1-alpha.2`. It reads sheets
whose form was **printed off its corner markers**. It also adds tools to see
and correct how a sheet was aligned, an optional review of readings that were
**close to a threshold**, and a required reviewer identity.

Everything in the
[`0.1.1-alpha.2` notes](https://github.com/sajidbuet/OMRFlow/releases/tag/v0.1.1-alpha.2)
still applies, including network-share/SMB intake being **not supported** and
the unsigned installer.

## Highlights

- **Sheets printed off their markers are read from the printing**
  (recognition engine `1.1`).
  - On some sheets the form sits up to about 0.4 of a bubble spacing off the
    corner markers.
  - When a sheet's measured offset is above 0.15 of a spacing, it is
    re-aligned to its printed form and read again.
  - On a real 6,400-sheet set, 278 sheets were re-aligned:
    - clean roll-number reads on them rose from 226 to 276;
    - *unusable* scan-quality verdicts fell from 24 to 0;
    - every other sheet read exactly as before;
    - total processing time did not increase.
- **Resolve > Original scan: Show markers** draws on the scan as it was fed:
  the detected corner markers, the orientation mark and the template's bubbles.
  The note under the scan says which way up the sheet was read.
- **Adjust alignment...** (was *Fix alignment...*) now works on **any** sheet.
  - It starts from the detected markers.
  - Move a marker or change the top edge, and the bubbles follow live.
  - Approving re-reads the sheet exactly as approved. The sheet is flagged as
    manually aligned and the approval is audited.
- **Resolve > Borderline...** (optional) lists values decided close to a
  threshold:
  - answers, Student ID and set-code positions, with an adjustable margin;
  - sheets whose print offset was just below the re-alignment point
    (0.10–0.15 pitch by default).

  Nothing is queued unless you tick it. Ticked items are resolved like any
  other item, and a corrected answer counts in the export and the marks.
- **File > Set Reviewer...**: the reviewer's name, email and phone are
  required.
  - The application asks for them at start-up and asks the person at the
    machine to confirm them at every start-up.
  - They are saved per Windows user.
  - The audit log keeps the name. Email and phone appear in the operator
    report and the evidence package.
- **Template Designer:**
  - **Background** replaces the reference image without losing zones. The new
    scan is aligned to the template's markers.
  - **Straighten** levels a tilted reference scan: *Auto* from the corner
    markers, or by hand from −10° to +10° in 0.05° steps, with a live preview.
- **Calibrate:** a **Stop** button for *Run All Tests*, and no freeze on a
  large sample. Adding more than 100 scans asks first, because each tested
  scan is kept in memory.

## Fixed

- Saving a template failed when its reference scan was on a different drive
  from the project, for example a USB stick. ("path is on mount 'E:'...")
- Calibrate froze on a large sample.

## Before you upgrade

- **An in-progress batch from an earlier build cannot be resumed**, because
  the recognition engine version changed. Finish it first, or start a new
  batch or reprocess.
- There is no database migration. However, a project in which borderline
  items were added cannot be opened in `0.1.1-alpha.2` (the older build does
  not know the new item types). Do not go back to an older build with such a
  project.

## Not yet qualified, and said plainly

- Print re-registration was measured on one 6,400-sheet set from one press.
  Its 0.15-pitch threshold is not yet validated on other print runs.
- The borderline margins are starting values, not calibrated ones.
- Background replacement, Straighten, Adjust alignment on registered sheets
  and Borderline review are tested by automated runs only. No operator has
  used them in a real exam yet.
- All earlier limitations remain: no real scanning-room qualification, SMB
  unsupported, unsigned installer.

## Installation

Download `OMRFlow-0.1.1-alpha.3-Setup-x64.exe` below and run it. It needs
64-bit Windows 10 1809 or newer, and has been built and tested on Windows 11
only. You can install it directly over `0.1.1-alpha.2`.

> The installer is **unsigned**, so SmartScreen warns about an unknown
> publisher, and some antivirus products have flagged earlier OMRFlow
> installers. Verify the checksum below before running it.

## SHA-256 Verification

```powershell
certutil -hashfile OMRFlow-0.1.1-alpha.3-Setup-x64.exe SHA256
```

Expected SHA-256 (also in `SHA256SUMS.txt`):

```text
(filled in after the release build)
```

If they differ, **do not install it** - download it again.

## Reporting problems

[Open an issue](https://github.com/sajidbuet/OMRFlow/issues/new/choose), but
**never attach an evidence package, candidate data or scans** to a public
issue. Send security or privacy problems through
[SECURITY.md](https://github.com/sajidbuet/OMRFlow/blob/main/SECURITY.md).

**Full changelog:**
[CHANGELOG.md](https://github.com/sajidbuet/OMRFlow/blob/main/CHANGELOG.md)
