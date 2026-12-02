"""Collecting scan files from what a user selected.

Purpose:
    Turn "these files" or "this folder" into an ordered list of images the
    pipeline can actually read, without surprising the user by silently
    including a spreadsheet or by listing ``scan10`` before ``scan2``.

Responsibilities:
    * :data:`SUPPORTED_SCAN_SUFFIXES` - the formats OMRFlow reads.
    * :func:`collect_scan_files` - expand files and folders into a sorted list.
    * :func:`collect_scan_files_resolved` - the same, with each file's resolved path.
    * :func:`natural_sort_key` - the ordering a human expects.

What does NOT belong here:
    * Reading or decoding the images. That is
      :mod:`omr_scanner.services.alignment_service`.
    * Any Qt file dialog; the GUI collects the selection and passes it here.

Why natural sorting:
    Scanners name their output ``scan1.jpg``, ``scan2.jpg`` ... ``scan10.jpg``,
    and plain lexicographic order puts ``scan10`` immediately after ``scan1``.
    That matters here beyond tidiness: batch order is the order results appear
    in, the order a reviewer walks through them, and - when two sheets carry the
    same roll number - the order that decides which one gets the plain name and
    which gets ``_a``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Iterable

SUPPORTED_SCAN_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"}
)
"""Image formats OMRFlow can decode.

Exactly the set OpenCV reads without an extra dependency. PDF is deliberately
absent: supporting it would mean adding a rasteriser to the runtime dependencies
for a format a scanner can always be asked to avoid, which
``development/ROADMAP.md`` defers rather than smuggles into Phase 3."""

_NUMBER_RUN = re.compile(r"(\d+)")


def natural_sort_key(path: Path) -> tuple[object, ...]:
    """Return a sort key that orders embedded numbers numerically.

    ``scan2.jpg`` sorts before ``scan10.jpg``; case is ignored so that
    ``IMG_2`` and ``img_10`` interleave the way a file manager shows them.

    Args:
        path: The file to derive a key for.

    Returns:
        A tuple of alternating text and integer parts, prefixed by the parent
        directory so that a multi-folder selection stays grouped by folder.
    """
    parts: list[object] = [str(path.parent).lower()]
    for chunk in _NUMBER_RUN.split(path.name.lower()):
        parts.append(int(chunk) if chunk.isdigit() else chunk)
    return tuple(parts)


def is_supported_scan(path: Path) -> bool:
    """Whether ``path`` looks like an image OMRFlow can read."""
    return path.suffix.lower() in SUPPORTED_SCAN_SUFFIXES


def collect_scan_files(
    selection: Iterable[Path], *, recursive: bool = False
) -> tuple[Path, ...]:
    """Expand a user's selection into an ordered list of scan files.

    Args:
        selection: Files and/or directories, in any order. A directory
            contributes the supported images it contains; an unsupported file
            is skipped rather than reported, because the user selected a folder
            and expects OMRFlow to pick out what it can read.
        recursive: Descend into sub-directories as well.

    Returns:
        Existing, supported image files, de-duplicated by resolved path and
        sorted with :func:`natural_sort_key`.
    """
    collected = collect_scan_files_resolved(selection, recursive=recursive)
    return tuple(path for path, _resolved in collected)


def collect_scan_files_resolved(
    selection: Iterable[Path], *, recursive: bool = False
) -> tuple[tuple[Path, Path], ...]:
    """:func:`collect_scan_files`, with each file's resolved path alongside it.

    The resolved path is what de-duplicates, and the Scan page needs it again
    to skip files already in its list - so it is handed back rather than
    worked out twice.

    Why ``os.scandir`` and not ``Path.glob`` + ``is_file`` + ``resolve``:
    those cost three system calls per file - about 7 s for a 6,400-sheet
    folder, measured. A directory listing already says which entries are
    files (on Windows without any further call), the extension is checked
    before anything touches the disk, and the folder is resolved once; only
    an entry that is itself a symbolic link is resolved on its own, because
    only there can ``folder.resolve() / name`` differ from ``resolve()``.
    """
    found: dict[Path, Path] = {}
    for entry in selection:
        if entry.is_dir():
            if recursive:
                for candidate in entry.glob("**/*"):
                    if is_supported_scan(candidate) and candidate.is_file():
                        found.setdefault(candidate.resolve(), candidate)
                continue
            _collect_folder(entry, found)
        elif is_supported_scan(entry) and entry.is_file():
            found.setdefault(entry.resolve(), entry)
    ordered = sorted(found.items(), key=lambda item: natural_sort_key(item[1]))
    return tuple((path, resolved) for resolved, path in ordered)


def _collect_folder(folder: Path, found: dict[Path, Path]) -> None:
    """Add ``folder``'s own supported image files to ``found`` (resolved -> as named)."""
    resolved_folder = folder.resolve()
    try:
        listing = os.scandir(folder)
    except OSError:
        return
    with listing:
        for item in listing:
            # Extension first, from the name alone: no disk access for a
            # spreadsheet or a thumbnail file.
            if PurePath(item.name).suffix.lower() not in SUPPORTED_SCAN_SUFFIXES:
                continue
            try:
                if not item.is_file():
                    continue
                symlink = item.is_symlink()
            except OSError:
                continue
            candidate = folder / item.name
            resolved = candidate.resolve() if symlink else resolved_folder / item.name
            found.setdefault(resolved, candidate)


__all__ = [
    "SUPPORTED_SCAN_SUFFIXES",
    "collect_scan_files",
    "collect_scan_files_resolved",
    "is_supported_scan",
    "natural_sort_key",
]
