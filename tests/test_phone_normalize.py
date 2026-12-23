"""Which phone numbers the real run will queue (scripts/promote_generated.normalize_phone)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from promote_generated import normalize_phone, to_message  # noqa: E402


@pytest.fixture(autouse=True)
def _cc(monkeypatch):
    monkeypatch.setenv("COUNTRY_CODE", "+61")


@pytest.mark.parametrize("raw", ["0", "", "   ", "00", "000 000", "61", "+61", None])
def test_no_usable_number_is_skipped(raw):
    assert normalize_phone(raw) is None


@pytest.mark.parametrize("raw,want", [
    ("0412 345 678", "+61412345678"),
    ("412345678", "+61412345678"),
    ("+61 412 345 678", "+61412345678"),
    ("61412345678", "+61412345678"),
])
def test_real_numbers_unchanged(raw, want):
    assert normalize_phone(raw) == want


def test_blank_phone_block_is_not_queued():
    msg, reason = to_message("", "SF1", "Lead", "Commodity Market Update\nhi")
    assert msg is None and reason == "null phone"
