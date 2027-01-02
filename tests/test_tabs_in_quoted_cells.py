"""An account list whose quoted cells end in a tab is divided at its commas on commit too, as its preview is. Synthetic files only."""
import pytest

from test_near_times import account
from test_ordinary_role_headers import _commit, preview

HEAD = ["账户开户名称", "开户人证件号码", "交易卡号", "交易账号", "账号开户时间", "账户余额", "可用余额", "币种", "开户网点", "账户状态"]


def _list(tab):
    rows = [HEAD, *([f"虚构{place}", f"SYN-ID-{place}", f"{account(place)}1", account(place), "2020-01-02", "1,234.50", "1,000.00", "CNY", "虚构支行", "正常"] for place in range(4))]
    return "\r\n".join(",".join(f'"{cell}{tab}"' for cell in row) for row in rows).encode() + b"\r\n"


@pytest.mark.parametrize("tab", ["\t", ""], ids=["tabs", "none"])
def test_a_list_with_tabs_in_its_cells_commits_as_previewed(client, make_case, tab):
    case = make_case("list")
    done = _commit(client, case, preview(client, case, _list(tab)))
    assert (done["stage"], done.get("error")) == ("done", None)
