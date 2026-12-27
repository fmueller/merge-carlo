import pytest

from merge_carlo.simulation.messages import quoted

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("Prüfer 日本 it's", '''"Prüfer 日本 it's"'''),
        # Terminal control, bidirectional override and isolate, line separator, line break
        ("a\x1b[31m\u202eb\u2066c\u2028d\n", r"'a\x1b[31m\u202eb\u2066c\u2028d\n'"),
        ("n" * 80, f"'{'n' * 80}'"),
        ("a" * 50 + "bc" + "d" * 29, f"'{'a' * 50}…{'d' * 29}'"),
        # An escape is never cut in the middle.
        ("\x1b" * 1_000, "'" + r"\x1b" * 50 + "…" + r"\x1b" * 29 + "'"),
    ],
)
def test_a_quoted_name_is_readable_and_bounded(name: str, shown: str) -> None:
    assert quoted(name) == shown
