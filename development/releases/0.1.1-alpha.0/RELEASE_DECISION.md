# `0.1.1-alpha.0` — owner release decision

**Decided 2026-12-01 by the project owner (Dr. Sajid Muhaimin Choudhury), on
the instruction: "Formally drop SMB from the 0.1.1 gate, record your
sample-sheet run as operator evidence, then tag. Release main version of
v0.1.1."** Recorded by Claude Code on that instruction.

This document is the decision record that
`docs/release/validation/0.1.1-alpha.0-release-gate/release-gate.json` cites
for every gate marked `WAIVED`. A waiver is not a pass: it records that a gate
was **not performed** and that the owner chose to release without it.

## 1. What is waived

| Gate (ACCEPTANCE_CRITERIA.md §8) | Status before | Decision | Consequence stated to users |
|---|---|---|---|
| **3** — SMB qualification passed and recorded | NOT PERFORMED (one machine, no share) | **WAIVED — dropped from the `0.1.1-alpha.0` gate** | Network-share (UNC/SMB) intake is **unqualified and unsupported** for this release; keep projects and scanner folders on a local disk. Known Limitations and the release notes say so. The tooling and procedure (`docs/release/SMB_QUALIFICATION.md`) remain, and the qualification moves to a later Alpha / pre-Beta gate. |
| **9** — RELEASE_CHECKLIST.md followed; published only on the owner's instruction | NOT PERFORMED (blocked by gate 3; clean-machine and person-only checks not done) | **WAIVED in part** | The owner's instruction to publish is now given. Checklist items **not performed** for this build: the clean-machine (Windows Sandbox) test, the accessibility pass, and an install → launch → uninstall round trip of the final installer. They are listed in the release notes. |

Every other required gate (1, 2, 4, 4a, 5, 6, 7, 8) keeps its recorded `PASS`
and evidence. The optional rows (real scanning room, fresh 100k run, F8,
clean machine, signing, power loss, production) are unchanged.

## 2. Operator evidence recorded for this release

**Owner-reported operator run (not a measured qualification).** On
2026-12-01 the owner reported that *the current `main` version worked okay,
with minor edits, on sample sheets*. That is the whole of the report:

- **Build:** `main` as of that date (the last code commit before this
  decision was `3b19b2f`, reports fixes of 2026-11-29). The exact commit and
  run date were not stated.
- **Data:** sample sheets; the number of sheets, the template and the source
  were not stated.
- **Outcome:** "worked okay with minor edits". No error counts, review rate,
  silent-error count, logs or exports were provided, and none are in the
  repository.

It therefore counts as **operator use by the owner**, and is recorded as such
— not as real examination-data qualification, not as scanning-room
qualification, and not as accuracy evidence.

## 3. Differences between the evidence and the released commit

The installed-build evidence (gates 4a, 5, 6) was collected on the candidate
`73e364b` (2026-10-07). The released commit additionally contains:

- the CI portability correction (`eb6d6dd`, 2026-10-08) — every GitHub job
  green at the time;
- the Reports fixes and statistics sheets (`3b19b2f`, 2026-11-29);
- the release-pipeline antivirus hardening of 2026-12-01 (PyInstaller
  bootloader compiled from source, Jsign Authenticode signing support,
  complete installer metadata) — packaging only, no product code;
- the golden-fixture update for `_xlfn.RANK.EQ` and the `PySide6<6.12` pin
  (`1a1d191`), the landing page and its Worker (`site/`), and the crash
  test case 2 fix (`b07d389`, test only).

The tag `v0.1.1-alpha.0` points at `b07d389`. It was first pushed at
`4b47136`; that run failed on a test race in crash case 2 before anything was
built or published, so the tag was moved to the fix (owner's decision,
2026-12-01).

These were **not** re-run through the installed-build campaign. The release
workflow re-runs `ruff`, `mypy`, the full suite on Windows and Ubuntu, the
packaging build and release verification from the tag before anything is
published.

## 4. Signing

No code-signing certificate exists yet. The release workflow signs with Jsign
when the repository secrets `OMRFLOW_SIGN_PFX_BASE64` /
`OMRFLOW_SIGN_PFX_PASSWORD` are configured; they are not, so
**`v0.1.1-alpha.0` is published unsigned**, as documented. A self-signed test
certificate was used only to exercise the pipeline and is never published.

## 5. What this decision does not change

- `0.1.1-alpha.0` remains an **Alpha**: results must be independently verified
  before operational use.
- Real scanning-room qualification, a fresh 100,000-sheet run, F8 and SMB are
  still required before the first Beta.
