import pytest

from voiceops.phone import normalize_phone


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("098450 12345", "+919845012345"),
        ("+91-98450-12345", "+919845012345"),
        ("9845012345", "+919845012345"),
        ("abc", None),
        ("", None),
        (None, None),
        ("12", None),
    ],
)
def test_normalize_phone_variants(raw, expected):
    assert normalize_phone(raw) == expected


def test_normalize_keeps_foreign_numbers():
    assert normalize_phone("+1 415 555 2671") == "+14155552671"
