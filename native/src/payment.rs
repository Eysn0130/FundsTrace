//! Deterministic gates on closed, versioned payment layouts. No permissive
//! substring checks: "未支付成功" is not an executed posting.

use pyo3::prelude::*;

#[pyfunction]
#[pyo3(signature = (way, status, required, layout=""))]
fn wallet_state(way: &str, status: &str, required: bool, layout: &str) -> &'static str {
    if required
        && matches!(
            status,
            "交易关闭" | "已关闭" | "支付失败" | "交易失败" | "已取消" | "付款失败" | "已撤销"
        )
    {
        return "failed_transaction";
    }
    let side = match way {
        "收入" | "入" | "收" | "进" | "贷" | "入账" | "转入" | "收款" => "in",
        "支出" | "出" | "支" | "付" | "借" | "出账" | "转出" | "付款" => "out",
        _ => return "invalid_direction",
    };
    match status {
        _ if !required => side,
        // The status names the receiver. Never swap the two parties to
        // repair a contradiction. “转账成功” and refund annotations can
        // occur on both sides and do not name the receiver.
        "已收款" | "已收钱" | "收款成功" | "已存入零钱" | "已存入零钱通" | "已存入余额"
            if side == "out" =>
        {
            "conflicting_direction"
        }
        "已转账" | "对方已收钱" | "对方已收款" if side == "in" => {
            "conflicting_direction"
        }
        "支付成功" | "提现成功" if layout == "wechat-statement" && side == "in" => {
            "conflicting_direction"
        }
        "充值成功" if layout == "wechat-statement" && side == "out" => "conflicting_direction",
        "交易成功" | "支付成功" | "转账成功" | "已转账" | "已收款" | "已存入零钱" | "已收钱"
        | "对方已收钱" | "已到账" | "充值成功" | "提现成功" | "退款成功" | "已退还" | "已退回"
        | "收款成功" | "还款成功" | "已退款" | "已全额退款" | "已部分退款" | "已存入零钱通"
        | "已存入余额" | "对方已收款" => side,
        _ => "unknown_status",
    }
}

/// "Not counted as income or expenditure" is not a direction. Only a
/// closed statement layout and two consistent columns identify an actual
/// movement. The final flag denotes a bank name, never a bank identity.
#[pyfunction]
fn wallet_move(
    layout: &str,
    cells: (&str, &str, &str, &str, &str, &str),
    bank: bool,
) -> Option<(&'static str, &'static str, &'static str)> {
    let (way, kind, item, method, peer, status) = cells;
    match (layout, way, status) {
        ("wechat-statement", "/", "支付成功")
            if matches!(peer, "" | "/") && matches!(item, "" | "/") =>
        {
            match (kind, method) {
                ("转入零钱通-来自零钱", "零钱") => Some(("out", "零钱", "零钱通")),
                ("零钱通转出-到零钱", "零钱通") => Some(("in", "零钱通", "零钱")),
                _ if bank && kind.strip_prefix("转入零钱通-来自") == Some(method) => {
                    Some(("in", "银行卡", "零钱通"))
                }
                (_, "零钱通") if bank && kind.starts_with("零钱通转出-到") => {
                    Some(("out", "零钱通", "银行卡"))
                }
                _ => None,
            }
        }
        ("alipay-statement", "不计收支", "交易成功") => {
            let base = matches!(method, "余额" | "支付宝余额" | "账户余额");
            match (kind, item, peer) {
                ("投资理财" | "其他", "转入" | "余额宝-单次转入" | "余额宝-自动转入", "余额宝")
                    if base =>
                {
                    Some(("out", "余额", "余额宝"))
                }
                (
                    "投资理财" | "其他",
                    "余额宝-转出到余额" | "余额宝-转出至余额" | "余额宝-转出到支付宝余额",
                    "余额" | "支付宝余额" | "账户余额",
                ) if method == "余额宝" => Some(("in", "余额宝", "余额")),
                ("账户存取", "提现-实时提现" | "提现-普通提现", _) if base && bank => {
                    Some(("out", "余额", "银行卡"))
                }
                _ => None,
            }
        }
        _ => None,
    }
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(wallet_state, m)?)?;
    m.add_function(wrap_pyfunction!(wallet_move, m)?)?;
    Ok(())
}
