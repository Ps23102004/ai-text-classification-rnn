"""File discovery for a folder of letter photos/PDFs.

Pure filesystem walk, no I/O beyond ``Path`` operations. Deterministic
ordering (sorted by path) so downstream batch processing (M7 ``scan``) is
reproducible run to run.
"""

from __future__ import annotations

from pathlib import Path

SUPPORTED_EXTENSIONS: frozenset[str] = frozenset(
    {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".txt"}
)


def _is_hidden(relative: Path) -> bool:
    """True if any path component (file or any containing directory,
    relative to the walk root) starts with a dot."""
    return any(part.startswith(".") for part in relative.parts)


def discover_files(root: Path) -> list[Path]:
    """Recursively find supported letter files under ``root``, sorted by path.

    Skips hidden files/directories (any path component starting with ``.``)
    and files whose extension is not in :data:`SUPPORTED_EXTENSIONS`. A
    ``.txt`` file that has a sibling of the same stem with an image/pdf
    extension is still returned once per file -- no dedup magic; callers
    that care about "one letter, one file" pick a single extension per
    folder themselves.
    """
    root = Path(root)
    found: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if _is_hidden(relative):
            continue
        if path.suffix.lower() in SUPPORTED_EXTENSIONS:
            found.append(path)
    return sorted(found)


__all__ = ["SUPPORTED_EXTENSIONS", "discover_files"]
