"""A reversal pair is matched whichever CNY spelling each leg writes.

Ruling (2026-12-04): rules must not contradict one another. A currency cell
reading CNH, 156, 本币 or 人民币 is CNY for the import (maintainer list F9),
so the archive reversal pairing reads it as CNY too; a foreign currency on one
leg still keeps the two apart.
"""
import pytest

from test_table_cancellations import round_trip, source


def _preview(client, rows):
    cid = client.post("/api/v1/cases", json={"name": "Synthetic CNY reversal pair"}).json()["id"]
    response = client.post(f"/api/v1/cases/{cid}/imports/preview",
                           files={"file": ("synthetic.zip", source(rows)[1])})
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.parametrize("original,reversal", [("CNH", "人民币"), ("156", "CNY"), ("本币", "RMB"), ("CNY", "CNY")])
def test_a_reversal_pairs_across_cny_spellings(client, original, reversal):
    witness, paid, reversed_ = round_trip()
    paid["交易币种"], reversed_["交易币种"] = original, reversal
    view = _preview(client, [witness, paid, reversed_])
    assert view["stats"]["reason_counts"].get("matched_cancellation") == 2, view["stats"]
    assert view["stats"]["currency_totals"] == {"CNY": "1.00"}


def test_a_foreign_leg_does_not_pair_with_a_cny_one(client):
    witness, paid, reversed_ = round_trip()
    paid["交易币种"], reversed_["交易币种"] = "CNH", "USD"
    view = _preview(client, [witness, paid, reversed_])
    assert "matched_cancellation" not in view["stats"]["reason_counts"], view["stats"]
