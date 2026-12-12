"""Real scanned sheets as the source of a stress or qualification run.

Purpose:
    Let the Phase 10 100,000-sheet campaign read **real scans** instead of
    synthetic renderings. A folder of real answer-sheet scans (for example the
    2,062 sheets of one real examination) is reused, deterministically, until
    the run reaches its sheet count. Every logical sheet is a real file the
    real recognition pipeline reads in full.

How a logical sheet maps to a real scan:
    Sheet ``index`` of a run with ``seed`` is pool member
    ``(index * STRIDE + seed) % len(pool)``. ``STRIDE`` is prime and larger
    than any expected pool, so consecutive sheets come from different scans,
    and every scan is used ``sheets / len(pool)`` times (give or take one).
    The mapping reads nothing but ``(seed, index)`` and the sorted pool, so
    sheet 78,431 is the same scan in the reference run and in every kill run.

Damaged sheets:
    :data:`DAMAGED_FRACTION` of the sheets are a *truncated* copy of their
    scan - the first :data:`DAMAGED_PREFIX_BYTES` bytes only, or half the file
    when it is smaller than twice that. That is what an
    interrupted copy from a scanner share really produces, so recognition
    meets a genuinely undecodable file, not a flag that claims one.

What this does not change:
    Nothing about the campaign's assertions. A real-scan run is compared with
    its own uninterrupted reference exactly like a synthetic one. It adds no
    claim about recognition *accuracy*: there is no independent ground truth
    for the real pixels here, only the requirement that every run reaches the
    same decision for the same sheet.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from pathlib import Path

SCAN_SUFFIXES: frozenset[str] = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp"})

STRIDE = 7_919
"""A prime larger than any expected pool, so the mapping is a permutation of
the pool whenever the pool size is not a multiple of it."""

DAMAGED_FRACTION = 0.01
DAMAGED_PREFIX_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class RealScanPool:
    """A fixed, sorted list of real scan files.

    Attributes:
        directory: Where the scans were found.
        paths: Every scan, sorted by name, so the order never depends on the
            file system's listing order.
    """

    directory: Path
    paths: tuple[Path, ...]

    @classmethod
    def from_directory(cls, directory: Path) -> RealScanPool:
        """Every image file directly inside ``directory``, sorted by name.

        Raises:
            ValueError: The directory holds no scan.
        """
        directory = directory.resolve()
        paths = tuple(
            sorted(
                (
                    path
                    for path in directory.iterdir()
                    if path.is_file() and path.suffix.lower() in SCAN_SUFFIXES
                ),
                key=lambda path: path.name,
            )
        )
        if not paths:
            raise ValueError(f"No scan images found in {directory}")
        if len(paths) % STRIDE == 0:  # pragma: no cover - a 7,919-multiple pool
            raise ValueError(f"A pool of {len(paths)} scans is a multiple of {STRIDE}")
        return cls(directory=directory, paths=paths)

    def __len__(self) -> int:
        """How many scans the pool holds."""
        return len(self.paths)

    def source_for_index(self, seed: int, index: int) -> Path:
        """The real scan logical sheet ``index`` is."""
        return self.paths[(index * STRIDE + seed) % len(self.paths)]

    @staticmethod
    def is_damaged(seed: int, index: int) -> bool:
        """Whether sheet ``index`` is a truncated copy of its scan."""
        return random.Random(f"{seed}:{index}:damaged").random() < DAMAGED_FRACTION

    def damaged_bytes(self, seed: int, index: int) -> bytes:
        """The truncated bytes a damaged sheet consists of."""
        source = self.source_for_index(seed, index)
        keep = min(DAMAGED_PREFIX_BYTES, source.stat().st_size // 2)
        with source.open("rb") as handle:
            return handle.read(keep)

    def fingerprint(self) -> str:
        """A digest of every scan's name and size: the pool's identity.

        Names and sizes, not contents - hashing 20 GB at every start would
        cost minutes. A pool edited in place to the same names and sizes
        would not be noticed; the campaign's semantic comparison would then
        fail, which is the safe direction.
        """
        digest = hashlib.sha256()
        for path in self.paths:
            digest.update(f"{path.name}\0{path.stat().st_size}\n".encode())
        return digest.hexdigest()

    def total_bytes(self) -> int:
        """The pool's size on disk."""
        return sum(path.stat().st_size for path in self.paths)


__all__ = [
    "DAMAGED_FRACTION",
    "DAMAGED_PREFIX_BYTES",
    "STRIDE",
    "RealScanPool",
]
