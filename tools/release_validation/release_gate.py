r"""The ``0.1.1-alpha.0`` release gate, evaluated from a committed matrix (revised phase 10).

``ACCEPTANCE_CRITERIA.md`` §8 lists what must all hold before the Alpha may be
published. This module reads the machine-readable matrix
(``docs/release/validation/0.1.1-alpha.0-release-gate/release-gate.json``),
refuses a matrix that leaves out a gate, uses a status other than ``PASS`` /
``FAIL`` / ``NOT PERFORMED`` / ``WAIVED``, or cites evidence that is not in the
repository, and computes the verdict mechanically:

* ``READY FOR OWNER RELEASE APPROVAL`` - every gate required for the Alpha is
  ``PASS``;
* ``READY FOR OWNER RELEASE APPROVAL — WITH OWNER WAIVERS`` - every required
  gate is ``PASS`` or ``WAIVED``, and at least one is ``WAIVED``;
* ``NOT READY FOR RELEASE — BLOCKERS REMAIN`` - otherwise, naming each blocker.

``WAIVED`` is the owner's recorded decision to release without a gate, not a
pass: it requires a ``waiver`` object naming who decided, when, why, and a
committed decision record, and the verdict and the rendered table both say
so. Policy (not machine-checkable here): a waiver records a gate that was
not performed; it must never be used to hide a ``FAIL``.

It never says "released": publication is the owner's act, outside this tool.

Usage::

    .venv\Scripts\python.exe -m tools.release_validation.release_gate            # verdict + table
    .venv\Scripts\python.exe -m tools.release_validation.release_gate --markdown out.md
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
MATRIX = (REPOSITORY_ROOT / "docs" / "release" / "validation" / "0.1.1-alpha.0-release-gate"
          / "release-gate.json")

STATUSES = ("PASS", "FAIL", "NOT PERFORMED", "WAIVED")
REQUIRED_GATES = ("1", "2", "3", "4", "4a", "5", "6", "7", "8", "9")
"""``ACCEPTANCE_CRITERIA.md`` §8, every item."""
WAIVER_FIELDS = ("by", "date", "reason", "decision")
"""What a ``WAIVED`` gate must state; ``decision`` is a committed file."""

READY = "READY FOR OWNER RELEASE APPROVAL"
READY_WITH_WAIVERS = "READY FOR OWNER RELEASE APPROVAL — WITH OWNER WAIVERS"
NOT_READY = "NOT READY FOR RELEASE — BLOCKERS REMAIN"


class MatrixError(ValueError):
    """The matrix itself is incomplete or malformed - never a verdict."""


@dataclass(frozen=True, slots=True)
class Gate:
    """One row of the matrix."""

    gate: str
    title: str
    required: bool
    status: str
    evidence: tuple[str, ...]
    note: str
    waiver: tuple[tuple[str, str], ...] = ()
    """``(field, value)`` pairs of the owner's waiver; empty unless ``WAIVED``."""


def load(path: Path = MATRIX) -> tuple[dict[str, Any], list[Gate]]:
    """Read and validate the matrix; raise :class:`MatrixError` for a defective one."""
    data = json.loads(path.read_text(encoding="utf-8"))
    gates: list[Gate] = []
    for item in data.get("gates", []):
        status = str(item.get("status", ""))
        if status not in STATUSES:
            raise MatrixError(f"gate {item.get('gate')}: status {status!r} not in {STATUSES}")
        waiver = item.get("waiver") or {}
        if status == "WAIVED":
            if not isinstance(waiver, dict):
                raise MatrixError(f"gate {item.get('gate')}: waiver must be an object")
            absent = [field for field in WAIVER_FIELDS if not str(waiver.get(field, "")).strip()]
            if absent:
                raise MatrixError(f"gate {item.get('gate')}: WAIVED without waiver {absent}")
            decision = str(waiver["decision"]).split("#", 1)[0]
            if not (REPOSITORY_ROOT / decision).exists() or not _tracked(decision):
                raise MatrixError(f"gate {item.get('gate')}: waiver decision {decision!r} is not "
                                  "a committed file")
        elif waiver:
            raise MatrixError(f"gate {item.get('gate')}: a waiver on a gate that is not WAIVED")
        gates.append(Gate(gate=str(item["gate"]), title=str(item["title"]),
                          required=bool(item["required"]), status=status,
                          evidence=tuple(item.get("evidence", ())),
                          note=str(item.get("note", "")),
                          waiver=tuple((field, str(waiver[field])) for field in WAIVER_FIELDS
                                       if field in waiver)))
    listed = [gate.gate for gate in gates]
    missing = [gate for gate in REQUIRED_GATES if gate not in listed]
    if missing:
        raise MatrixError(f"the matrix leaves out §8 gate(s) {missing}")
    if len(set(listed)) != len(listed):
        raise MatrixError("a gate is listed twice")
    for gate in gates:
        if gate.gate in REQUIRED_GATES and not gate.required:
            raise MatrixError(f"§8 gate {gate.gate} must be required for the Alpha")
        if gate.status == "PASS" and not gate.evidence:
            raise MatrixError(f"gate {gate.gate} passes with no evidence cited")
        for reference in gate.evidence:
            relative = reference.split("#", 1)[0]
            target = REPOSITORY_ROOT / relative
            if not target.exists():
                raise MatrixError(f"gate {gate.gate}: evidence {reference!r} is not in the "
                                  "repository")
            if not _tracked(relative):
                raise MatrixError(f"gate {gate.gate}: evidence {reference!r} exists here but is "
                                  "not committed (ignored or untracked)")
    return data, gates


def _tracked(relative: str) -> bool:
    """Whether git tracks ``relative`` - a file on disk that is not committed is no evidence.

    Found in revised phase 10: ``*.log`` evidence files were ignored by
    ``.gitignore``, present in the working tree and absent from a clean
    checkout. Outside a Git checkout (an exported tree) existence is all
    there is to check.
    """
    import subprocess

    if not (REPOSITORY_ROOT / ".git").exists():
        return True
    try:
        done = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", relative], cwd=REPOSITORY_ROOT,
            capture_output=True, text=True, timeout=30, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return True  # no git available: cannot tell, existence was checked
    return done.returncode == 0


def verdict(gates: list[Gate]) -> tuple[str, list[Gate]]:
    """The release verdict and the blocking gates."""
    blockers = [gate for gate in gates if gate.required and gate.status not in ("PASS", "WAIVED")]
    if blockers:
        return NOT_READY, blockers
    waived = any(gate.required and gate.status == "WAIVED" for gate in gates)
    return (READY_WITH_WAIVERS if waived else READY), []


def waived(gates: list[Gate]) -> list[Gate]:
    """The required gates released without, on the owner's recorded decision."""
    return [gate for gate in gates if gate.required and gate.status == "WAIVED"]


def render_markdown(data: dict[str, Any], gates: list[Gate]) -> str:
    """The human-readable matrix with the computed verdict."""
    decided, blockers = verdict(gates)
    lines = [
        f"# `{data.get('version', '0.1.1-alpha.0')}` release gate",
        "",
        f"Evaluated by `tools/release_validation/release_gate.py` from `release-gate.json` "
        f"(candidate commit `{data.get('candidate_commit', '?')}`, recorded "
        f"{data.get('recorded', '?')}).",
        "",
        f"**Verdict: {decided}**",
        "",
    ]
    if blockers:
        lines += ["Blocking:", ""] + [f"- gate {gate.gate} - {gate.title}: **{gate.status}**"
                                      for gate in blockers] + [""]
    for gate in waived(gates):
        detail = dict(gate.waiver)
        lines += [f"**Waived by the owner** - gate {gate.gate} - {gate.title}: not performed; "
                  f"waived by {detail['by']} on {detail['date']} "
                  f"(decision record `{detail['decision']}`). Reason: {detail['reason']}", ""]
    lines += ["| Gate | Required for alpha.0 | Status | Evidence | Note |", "|---|---|---|---|---|"]
    for gate in gates:
        evidence = "<br>".join(f"`{item}`" for item in gate.evidence) or "-"
        lines.append(f"| {gate.gate} {gate.title} | {'Yes' if gate.required else 'No'} | "
                     f"**{gate.status}** | {evidence} | {gate.note.replace('|', '/')} |")
    lines += ["", "No tag or release is created by this evaluation; publication is the "
                  "owner's decision.", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Print the verdict; ``0`` when ready, ``1`` when blockers remain, ``2`` for a bad matrix."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--matrix", type=Path, default=MATRIX)
    parser.add_argument("--markdown", type=Path, help="also write the rendered matrix here")
    arguments = parser.parse_args(argv)
    try:
        data, gates = load(arguments.matrix)
    except (MatrixError, OSError, KeyError, json.JSONDecodeError) as exc:
        print(f"defective release-gate matrix: {exc}", file=sys.stderr)
        return 2
    decided, blockers = verdict(gates)
    print(decided)
    for gate in gates:
        print(f"  {gate.status:14s} {'required' if gate.required else 'optional':9s} "
              f"{gate.gate:3s} {gate.title}")
    if arguments.markdown:
        arguments.markdown.write_text(render_markdown(data, gates), encoding="utf-8")
    return 0 if not blockers else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
