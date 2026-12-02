# OMRFlow 0.1.1-alpha.1

**Release status: Alpha**

> ⚠️ OMRFlow is currently undergoing real examination-data qualification.
> **Generated results should be independently verified before operational
> use.** See [Known Limitations](https://github.com/sajidbuet/OMRFlow/blob/main/docs/wiki/Known-Limitations.md).

`0.1.1-alpha.1` adds **exam-day evidence collection**: an opt-in record of an
exam day - detailed logs, recognition images, run performance, what the
operator did, sheets they flagged and their end-of-session report - exported
as one package to take to the development team. It is how OMRFlow's
"not validated" warnings will eventually be retired: with real, hand-checked
exam evidence.

Everything in the
[`0.1.1-alpha.0` notes](https://github.com/sajidbuet/OMRFlow/releases/tag/v0.1.1-alpha.0)
still applies, including the owner's waivers (network-share/SMB intake is
**not supported**) and the unsigned installer.

## Highlights

- **File > Settings > Evidence collection (exam day)** - off by default. While
  on, a status-bar label says so, and OMRFlow keeps in the project's
  `evidence` folder:
  - detailed (debug) logs;
  - recognition images for failed and review sheets (or every sheet, or none);
  - performance samples during every scan run;
  - an activity log of stages, time spent, commands, dialogs, runs, errors and
    freezes - names and counts only, never candidate data.
- **Flag Sheet...** in Resolve - note a sheet for the development team:
  *verified correct* by hand, read wrongly, roll/ID wrong, alignment, scan
  quality. It changes nothing in the results.
- **Tools > Operator Report...** - scanner and settings, paper problems, time
  and ease per stage, problems, hand-check counts, confidence.
- **Tools > Export Evidence Package...** - one ZIP or folder: a consistent copy
  of the project, the scans, logs, notes, reports, the audit ledger as CSV and
  a `SUMMARY.md`, every file listed with its SHA-256 in `manifest.json`.

**The evidence package contains candidate data** (roll numbers, answers,
scores, scanned sheets). Carry it to the development team yourself; never
attach it to a public issue. Nothing is ever sent over a network.

How to use it on exam day:
[User guide - Collecting evidence on exam day](https://github.com/sajidbuet/OMRFlow/blob/main/docs/USER_GUIDE.md#collecting-evidence-on-exam-day).

## Not yet qualified, and said plainly

- Evidence collection is **tested, not operator-validated**: automated and
  scripted runs only; nobody has used it in a real exam yet.
- Sheets flagged *verified correct* are chosen by the operator, so they are a
  convenience sample, not an accuracy measurement.
- All `0.1.1-alpha.0` limitations remain (no real scanning-room qualification,
  unvalidated scan-quality defaults, SMB unsupported, unsigned installer).

## Installation

Download `OMRFlow-0.1.1-alpha.1-Setup-x64.exe` below and run it. Windows 10
1809 or newer, 64-bit; built and tested on Windows 11 only. Install over
`0.1.1-alpha.0` directly: no database migration, and projects remain
openable in `0.1.1-alpha.0`.

> The installer is **unsigned**, so SmartScreen warns about an unknown
> publisher and some antivirus products (AVG was reported) have flagged
> earlier OMRFlow installers. Verify the checksum below before running it.

## Fixed

- The Scan stage's end-of-batch summary was never written to the log (a
  formatting error); it now is, with the worker count.
- The Settings dialog scrolls, so it fits a 1366x768 screen at 175% scaling.
- Crash-test harness races (test code only) found by the `0.1.1-alpha.0`
  release runs.

## SHA-256 Verification

```powershell
certutil -hashfile OMRFlow-0.1.1-alpha.1-Setup-x64.exe SHA256
```

Expected SHA-256 (also in `SHA256SUMS.txt`):

```text
c0ccf4f4c95a71667f07b5cadc6e76aa6c9e67a85df035d896d003d4b83dc160
```

If they differ, **do not install it** - download it again.

## Reporting problems

[Open an issue](https://github.com/sajidbuet/OMRFlow/issues/new/choose) - but
**never attach an evidence package, candidate data or scans** to a public
issue. Security or privacy problems go through
[SECURITY.md](https://github.com/sajidbuet/OMRFlow/blob/main/SECURITY.md).

**Full changelog:**
[CHANGELOG.md](https://github.com/sajidbuet/OMRFlow/blob/main/CHANGELOG.md)
