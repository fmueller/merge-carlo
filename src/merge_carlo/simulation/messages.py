"""Put names that people declared into messages, whatever they hold."""

from typing import Literal

_MAX_SHOWN = 80
_SHOWN_END = 29

type DeclaredIn = Literal["scenarios", "assumptions"]


class DeclarationError(ValueError):
    """A problem with what the scenarios or assumption sets declare.

    `declared_in` tells a caller that read them from files which of the files to name.
    """

    def __init__(self, message: str, *declared_in: DeclaredIn) -> None:
        super().__init__(message)
        self.declared_in = declared_in


def printable(text: str) -> str:
    """Escape what could control a terminal or reorder a line; letters of any script stay as they are."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in text)


def quoted(name: str) -> str:
    """Return a name in quotes and escaped; a long one keeps its start, to search for, and its end, to tell it apart."""
    if len(name) > _MAX_SHOWN:
        name = f"{name[: _MAX_SHOWN - _SHOWN_END - 1]}…{name[-_SHOWN_END:]}"
    return repr(name)
