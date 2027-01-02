"""An account list whose quoted cells end in a tab is divided at its commas on commit too, as its preview is. Synthetic files only."""
import pytest

from test_near_times import account
from test_ordinary_role_headers import _commit, preview

HEAD = ["账户开户名称", "开户人证件号码", "交易卡号", "交易账号", "账号开户时间", "账户余额", "可用余额", "币种", "开户网点", "账户状态"]


def _blank(tab):
    """A wider list with empty cells, which the preview keeps as other material (fault 11)."""
    head = [*HEAD[:8], "开户网点代码", "开户网点", "账户状态", "钞汇标志名称", "销户日期", "账户类型", "备注", "账号开户银行", "销户网点", "最后交易时间"]
    rows = [head, *([f"虚构{place}", f"SYN-ID-{place}", f"{account(place)}1", account(place), "2020-01-01 00:00:00", "10.00", "10.00", "人民币", "", "",
                     "正常", "", "", "个人账户", "", "虚构银行", "", "2024-03-04 12:00:00"] for place in range(2))]
    return "\n".join(",".join(f'"{cell}{tab}"' for cell in row) for row in rows).encode() + b"\n"


def _list(tab):
    rows = [HEAD, *([f"虚构{place}", f"SYN-ID-{place}", f"{account(place)}1", account(place), "2020-01-02", "1,234.50", "1,000.00", "CNY", "虚构支行", "正常"] for place in range(4))]
    return "\r\n".join(",".join(f'"{cell}{tab}"' for cell in row) for row in rows).encode() + b"\r\n"


@pytest.mark.parametrize("build", [_list, _blank])
@pytest.mark.parametrize("tab", ["\t", ""], ids=["tabs", "none"])
def test_a_list_with_tabs_in_its_cells_commits_as_previewed(client, make_case, tab, build):
    case = make_case("list")
    done = _commit(client, case, preview(client, case, build(tab)))
    assert (done["stage"], done.get("error")) == ("done", None)
