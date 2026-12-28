"""Refuse an output directory that a command must not write to."""

from pathlib import Path


class OutputError(ValueError):
    """The output directory cannot be used. The message is fixed text."""


def require_empty(out: Path) -> None:
    if out.is_symlink() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        raise OutputError("output directory must be empty or absent, not a file or symlink")
