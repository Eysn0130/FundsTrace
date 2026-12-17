"""The shape of a joint account-or-card cell (账卡号), shared by the import and tracing."""
import pytest

from app.account_keys import identifier_shape, luhn, unusable_identifier


@pytest.mark.parametrize("value,shape", [
    ("4111111111111111", "card"),               # 16 digits, Luhn
    ("4111 1111 1111 1111", "card"),            # spelling of the same card
    ('="4111111111111111"', "card"),
    ("4111111111111112", "account"),            # card length, no Luhn
    ("6222000040000004", "account" if not luhn("6222000040000004") else "card"),
    ("12345678", "account"),
    ("1234567", None),                          # too short
    ("SYN-ACC-0001", None),                     # letters
    ("6222********1111", None),                 # masked
    ("0000000000", None),
    ("6.22E+18", None),
    ("", None),
    (None, None),
])
def test_identifier_shape(value, shape):
    assert identifier_shape(value) == shape


@pytest.mark.parametrize("value,unusable", [("", True), (None, True), ("6222****1111", True), ("0000-0000", True),
                                            ("6.22E+18", True), ("SYN-WALLET-01", False), ("1234567", False),
                                            ("4111111111111111", False)])
def test_only_blank_masked_zero_or_scientific_values_identify_no_one(value, unusable):
    assert unusable_identifier(value) is unusable


def test_a_scientific_notation_number_still_reads_as_a_damaged_partial():
    # The shape check must not replace the partial-number reading's own pattern.
    from app.account_keys import partial_number
    kind, prefixes, fits, _ = partial_number("6.22848E+18")
    assert kind == "damaged" and "622848" in prefixes and fits("6228480000000000000")
