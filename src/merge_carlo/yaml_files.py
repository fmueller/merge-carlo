"""Read YAML files that people write, and say what to change in a file that cannot be used.

Collection and simulation both use this module, so it imports neither.
"""

import json
import math
from collections.abc import Hashable
from contextlib import suppress
from pathlib import Path
from typing import Any, cast

import yaml
from pydantic import BaseModel, ValidationError

_MAX_FILE_BYTES = 1_000_000
# Measured in docs/configuration.md, "Limits on attempts and aliases".
_MAX_EXPANDED_VALUES = 3_000_000
# Far more than any block can use, so that unknown keys, which are errors, stay few however often aliases repeat them.
_MAX_BLOCK_KEYS = 100
# A text counts as one value up to the first length, and as one more for each step beyond it. So what is beyond the
# first length stays below 12 MB in all texts of a file, with aliases written out.
_FREE_CHARACTERS = 100
_CHARACTERS_PER_VALUE = 4
_MAX_DIGITS = 4_300  # Python writes no longer whole number, so a run could not be saved.

_NUMBER_TAGS = ("tag:yaml.org,2002:int", "tag:yaml.org,2002:float")
_EMPTY_KEY = "a key is empty; write its name or remove it"
_MERGE = object()  # equal to no key in a file, not even to a quoted "<<"


type _Pair = tuple[yaml.Node, yaml.Node]
# Blocks whose `<<` is being resolved, with the keys beside it.
type _Merging = dict[yaml.Node, dict[Hashable, _Pair]]


class _FileError(yaml.YAMLError):
    """A problem whose message tells the author what to change; `unquoted` says it without text from the file.

    `key` is the only text from the file in the message, if a contract can know it.
    """

    def __init__(self, cause: str, unquoted: str | None = None, key: str | None = None) -> None:
        super().__init__(cause)
        self.unquoted = unquoted or cause
        self.key = key


class _Loader(yaml.SafeLoader):
    """Safe loader that refuses what PyYAML silently drops, and files that aliases make too large.

    It resolves `<<` itself, because PyYAML 6.0.4 lets the last of several merged mappings win.
    """

    _sizes: dict[yaml.Node, int]
    _merged: int
    _partial: set[yaml.Node]  # blocks that merge a block around them, which was not complete then

    def construct_document(self, node: yaml.Node) -> Any:
        self._sizes = {}
        self._merged = 0
        self._partial = set()
        self._expand(node)
        return super().construct_document(node)

    def _expand(self, node: yaml.Node, owner: yaml.Node | None = None, merging: _Merging | None = None) -> int:
        """Resolve merges and return how many keys, values and entries the node has with every alias written out.

        A long text counts as several. `owner` is the key that the node belongs to, for messages.
        """
        if node in self._sizes:
            if not self._sizes[node]:
                raise _FileError(f"the block on line {_line(node)} contains an alias of itself")
            if node in self._partial:
                # What it holds would depend on the order in which PyYAML builds the blocks.
                raise _FileError(
                    f"the block on line {_line(node)} merges a block around it, so no alias can repeat it; "
                    "write its keys out"
                )
            return self._sizes[node]
        self._sizes[node] = 0
        size = 1
        if isinstance(node, yaml.ScalarNode) and len(node.value) > _FREE_CHARACTERS // 12:
            # The saved run repeats the text as JSON, where a character can take 12.
            length = len(json.dumps(node.value)) - 2
            if node.tag == "tag:yaml.org,2002:binary":
                length *= 5  # four characters can stand for three control characters, each of which takes six
            size += max(0, length - _FREE_CHARACTERS) // _CHARACTERS_PER_VALUE
        elif isinstance(node, yaml.SequenceNode):
            size += sum(self._expand(item, owner) for item in node.value)
        elif isinstance(node, yaml.MappingNode):
            self._merge(node, owner, merging or {})
            size += sum(self._expand(pair[0], owner) + self._expand(pair[1], pair[0]) for pair in node.value)
        if node.tag in _NUMBER_TAGS:
            self._check_number(node, owner)
        self._limit(size)
        self._sizes[node] = size
        return size

    def _check_number(self, node: yaml.Node, owner: yaml.Node | None) -> None:
        text = str(self.construct_scalar(cast(yaml.ScalarNode, node)))
        if len(text) <= _MAX_DIGITS // 2:  # also in base 16, no character stands for two digits
            return
        if ":" in text and len(text) > 10_000:
            # PyYAML reads 1:30 as base 60, in time that grows with the square of the length.
            problem = "is too long; write it without colons"
        else:
            try:
                number = self.construct_object(node)
                if not isinstance(number, int) or abs(number) < 10**_MAX_DIGITS:
                    return
            except ValueError:
                if sum(char.isdigit() for char in text) <= _MAX_DIGITS:
                    raise
            problem = f"has more than {_MAX_DIGITS} digits; write a shorter one"
        name = "" if owner is None else f" for {_name(owner)}"
        raise _FileError(f"line {_line(node)}: the number{name} {problem}", f"line {_line(node)}: the number {problem}")

    def _merge(self, node: yaml.MappingNode, owner: yaml.Node | None, merging: _Merging) -> None:
        is_set = node.tag == "tag:yaml.org,2002:set"
        own: dict[Hashable, _Pair] = {}
        for pair in node.value:
            is_merge = pair[0].tag == "tag:yaml.org,2002:merge"
            self._expand(pair[0], owner)
            if not is_merge and _MERGE not in own:
                # In document order, so that a long chain of aliases does not nest. Later values follow the merge.
                self._expand(pair[1], pair[0])
            key = _MERGE if is_merge else self._key(pair[0])
            if key in own:
                lines = f"line {_line(own[key][0])} and again on line {_line(pair[0])}"
                fix = "write one list, as in <<: [*first, *second]" if is_merge else "join them or delete one"
                raise _FileError(
                    f"the key {_name(pair[0])} is set on {lines}; {fix}",
                    f"a key is set on {lines}; {fix}",
                    _name(pair[0]),
                )
            if key is None and not pair[0].value and not is_set:
                raise _FileError(f"line {_line(pair[0])}: {_EMPTY_KEY}")
            if not is_merge and not is_set and not isinstance(key, str):
                raise _FileError(
                    f"line {_line(pair[0])}: the key {_name(pair[0])} is not text, and every known key is; remove it",
                    f"line {_line(pair[0])}: a key is not text, and every known key is; remove it",
                )
            own[key] = pair
        merge = own.pop(_MERGE, None)
        if merge is not None:
            node.value = list((self._copied(merge, {**merging, node: own}) | own).values())
        if len(node.value) > _MAX_BLOCK_KEYS and not is_set:
            raise _FileError(f"the block on line {_line(node)} has more than {_MAX_BLOCK_KEYS} keys")

    def _copied(self, merge: _Pair, merging: _Merging) -> dict[Hashable, _Pair]:
        """Return what `<<` copies, in the order of PyYAML 6.0.3, also what a key beside it then replaces.

        A block that merges itself, also through other merges, adds only the keys beside its own `<<`.
        """
        blocks: list[list[_Pair]] = []
        around: set[yaml.Node] = set()
        for source in merge[1].value if isinstance(merge[1], yaml.SequenceNode) else [merge[1]]:
            if not isinstance(source, yaml.MappingNode):
                raise _FileError(f"line {_line(merge[0])}: << needs a mapping or a list of mappings")
            if source in merging:
                around.add(source)
                pairs = list(merging[source].values())
            else:
                self._expand(source, merging=merging)
                pairs = source.value
            self._merged += 1 + len(pairs)
            self._limit(self._merged)
            blocks.append(pairs)
        if around:
            chain = list(merging)
            self._partial.update(chain[min(map(chain.index, around)) + 1 :])
        # Backwards, so that the first block wins.
        return {self._key(pair[0]): pair for pairs in reversed(blocks) for pair in pairs}

    def _key(self, node: yaml.Node) -> Hashable:
        if node.tag == "tag:yaml.org,2002:value":  # a plain =, which PyYAML reads as text only later
            return str(node.value)
        key = self.construct_object(node)
        if not isinstance(key, Hashable):
            raise _FileError(f"line {_line(node)}: a key must be a single value")
        return key

    def _timestamp(self, node: yaml.Node) -> Any:
        # PyYAML accepts a block with the key = here, and then reads that block as text.
        if not isinstance(node, yaml.ScalarNode):
            raise _FileError(f"line {_line(node)}: a !!timestamp must be a single value")
        return self.construct_yaml_timestamp(node)

    @staticmethod
    def _limit(size: int) -> None:
        if size > _MAX_EXPANDED_VALUES:
            raise _FileError(
                f"aliases expand the file to more than {_MAX_EXPANDED_VALUES} keys and values; "
                "repeat shorter blocks or texts, or split the file"
            )


_Loader.add_constructor("tag:yaml.org,2002:timestamp", _Loader._timestamp)


def _line(node: yaml.Node) -> int:
    return int(node.start_mark.line) + 1


def _name(key: yaml.Node) -> str:
    """Return a key as written, but leave room for the advice after a long one."""
    return str(key.value)[:80] or "''" if isinstance(key, yaml.ScalarNode) else "in a block"


def _short(text: str) -> str:
    return text if len(text) <= 80 else f"{text[:80]}…"


# Errors inside these fields name the chosen kind after the field, such as `packaging.bounded`. It is no key.
_FIELDS_WITH_KINDS = frozenset(
    ("active_service", "demand", "packaging", "flake_probability", "probability", "delay_seconds", "duration_seconds")
)


def _location(kind: str, parts: tuple[int | str, ...]) -> str:
    """Name only what is in the file; pydantic also marks a wrong key with `[key]` after it."""
    if parts[-1:] == ("[key]",) and kind != "extra_forbidden":
        parts = parts[:-1]
    return ".".join(
        str(part)[:80] for before, part in zip(("", *parts), parts, strict=False) if before not in _FIELDS_WITH_KINDS
    )


def _number_as_text(kind: str, value: object) -> str | None:
    """Return how to write a number that YAML read as text, such as 1e2 or a quoted one."""
    if kind not in ("float_type", "int_type", "int_parsing") or not isinstance(value, str):
        return None
    if kind != "float_type":
        with suppress(ValueError):
            return str(int(value))
    try:
        number = float(value)
    except ValueError:
        return None
    if kind != "float_type":
        # From 2**53 on, a float can stand for another whole number than the text.
        return str(int(number)) if number.is_integer() and abs(number) < 2**53 else None
    if not math.isfinite(number):
        return None
    # YAML needs a point and a sign for an exponent, as in 1.0e+20.
    return yaml.safe_dump(number).split()[0]


def printable(text: str) -> str:
    """Escape what could control a terminal or reorder a line; letters of any script stay as they are."""
    return "".join(char if char.isprintable() else ascii(char)[1:-1] for char in text)


def invalid(path: Path, cause: str) -> ValueError:
    message = f"invalid configuration {path.name}: {cause}"
    # Keys and tags come from the file, so they may hold terminal controls or be very long.
    return ValueError(printable(message[:500]))


def read_yaml(path: Path, *, names: frozenset[str] | None = None) -> Any:
    """Read one file. With `names`, messages hold no value of it, and no key but these."""
    with path.open("rb") as stream:
        raw = stream.read(_MAX_FILE_BYTES + 1)
    if len(raw) > _MAX_FILE_BYTES:
        raise invalid(path, "exceeds one megabyte")
    try:
        return yaml.load(raw.decode("utf-8"), Loader=_Loader)
    except RecursionError:
        raise invalid(path, "nested too deeply") from None
    except _FileError as exc:
        raise invalid(path, str(exc) if names is None or exc.key in names else exc.unquoted) from None
    # PyYAML leaks lookup, attribute and arithmetic errors for a tag whose value does not fit.
    except (yaml.YAMLError, ValueError, LookupError, AttributeError, ArithmeticError):
        raise invalid(path, "not valid YAML") from None


def validated[ModelT: BaseModel](
    path: Path, value: object, model: type[ModelT], *, names: frozenset[str] | None = None
) -> ModelT:
    """Check what `read_yaml` returned. With `names`, messages hold no value of the file, and no unknown key but these.

    An unknown key can be one of `names` that is in the wrong place.
    """
    try:
        return model.model_validate(value)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False)[0]
        location, cause = _location(first["type"], first["loc"]), first["msg"]
        cut, end = len("Input tag '") + 80, cause.rfind("' found using ")
        if first["type"] == "union_tag_invalid" and end > cut:
            cause = f"{cause[:cut]}…{cause[end:]}"
        is_empty_key = first["loc"][-1:] == ("",)
        if first["type"] == "extra_forbidden" and (
            is_empty_key or (names is not None and first["loc"][-1] not in names)
        ):
            # The last part of the location is the unknown key itself.
            location = _location(first["type"], first["loc"][:-1])
            known = (
                f"the known ones are {', '.join(sorted(names))}"
                if names
                else "merge-carlo schema exports the known ones"
            )
            cause = _EMPTY_KEY if is_empty_key else f"unknown key; {known}"
        number = _number_as_text(first["type"], first["input"]) if names is None else None
        if number is not None:
            cause = f"write {_short(number)} without quotes; YAML reads {_short(first['input'].strip())} as text"
        raise invalid(path, f"{location}: {cause}" if location else cause) from None
    except RecursionError:
        raise invalid(path, "nested too deeply") from None
