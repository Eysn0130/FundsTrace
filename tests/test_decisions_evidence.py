"""The shared shape of the review's evidence tools."""
import pytest

from app.services.decisions import evidence


def test_a_finding_within_its_limit_is_kept_and_a_longer_one_is_cut_and_marked():
    assert evidence.render("列 3 非空 12 行", 300) == ("列 3 非空 12 行", False)
    text, cut = evidence.render("甲" * 400, 300)
    assert cut and len(text) == 300 and text.endswith("（已截断）")
    with pytest.raises(ValueError):
        evidence.render("x", 3)
