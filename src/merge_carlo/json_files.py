"""Refuse a key that a JSON file sets twice in one object, of which `json` would keep only the last value."""

from collections.abc import Container


class RepeatedKeyError(ValueError):
    """An object sets a key twice. The key can be private text, so the message leaves it out."""

    def __init__(self, key: str) -> None:
        super().__init__("a key is set twice in one object; delete one")
        self._key = key

    def describe(self, known: Container[str]) -> str:
        """Say what to change, and name the key only if it is known."""
        return f"the key {self._key} is set twice in one object; delete one" if self._key in known else str(self)


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Build one JSON object; pass this to `json.loads` as `object_pairs_hook`."""
    result = dict(pairs)
    if len(result) < len(pairs):
        seen: set[str] = set()
        for key, _ in pairs:
            if key in seen:
                raise RepeatedKeyError(key)
            seen.add(key)
    return result
