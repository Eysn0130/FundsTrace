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

/// A complete issuing UID followed by at most two balanced groups. The
/// caller retains Python's Unicode whitespace and null-spelling semantics.
/// A second possible UID anywhere in the suffix makes the cell ambiguous.
#[pyfunction]
fn alipay_holder(value: &str) -> PyResult<Option<(&str, &str)>> {
    fn uid(s: &[u8]) -> bool {
        s.starts_with(b"2088") && s[4..].iter().all(u8::is_ascii_digit)
    }
    if value.len() < 16 || !uid(&value.as_bytes()[..16]) {
        return Ok(None);
    }
    // The UID check established a UTF-8 boundary at byte 16.
    let (account, tail) = value.split_at(16);
    if tail.as_bytes().windows(16).any(uid) {
        return Ok(None);
    }
    let mut expected = [')'; 64];
    let (mut depth, mut groups, mut start) = (0, 0, 0);
    let mut title = "";
    for (position, ch) in tail.char_indices() {
        match ch {
            '(' | '（' => {
                if depth == 0 {
                    if groups == 2 {
                        return Ok(None);
                    }
                    start = position + ch.len_utf8();
                }
                if depth == expected.len() {
                    return crate::declined();
                }
                expected[depth] = if ch == '(' { ')' } else { '）' };
                depth += 1;
            }
            ')' | '）' => {
                if depth == 0 || ch != expected[depth - 1] {
                    return Ok(None);
                }
                depth -= 1;
                if depth == 0 {
                    if groups == 0 {
                        title = &tail[start..position];
                    }
                    groups += 1;
                }
            }
            _ if depth == 0 => return Ok(None),
            _ => {}
        }
    }
    Ok((depth == 0).then_some((account, title)))
}

// Each scope is one already validated (issuing account, order number).
// Keep the positions, not a product of every balance line and order.
// A third entry with other ends still prevents proof in the caller.
type Posting<'a> = (
    usize,
    bool,
    Option<&'a str>,
    Option<&'a str>,
    Option<&'a str>,
);
type Sides = (Vec<usize>, Vec<usize>);

fn issuing_number(account: &str) -> Option<u64> {
    let digits = account.strip_prefix("支付宝·用户ID·")?;
    if digits.len() != 16
        || !digits.starts_with("2088")
        || !digits.bytes().all(|b| b.is_ascii_digit())
    {
        return None;
    }
    digits.parse().ok()
}

// No map or Python lists to allocate for a single possible pair.
#[pyfunction]
fn same_alipay_ends(
    payer: Option<&str>,
    payee: Option<&str>,
    other_payer: Option<&str>,
    other_payee: Option<&str>,
) -> bool {
    payer != payee
        && payer == other_payer
        && payee == other_payee
        && payer.and_then(issuing_number).is_some()
        && payee.and_then(issuing_number).is_some()
}

#[pyfunction]
fn alipay_competition(py: Python<'_>, entries: &Bound<'_, PyAny>) -> PyResult<Vec<Sides>> {
    use pyo3::exceptions::PyMemoryError;
    use std::collections::HashMap;

    let page = crate::page::pin(entries)?;
    let rows = crate::page::read::<Posting<'_>>(&page)?;
    py.detach(move || {
        let mut positions = HashMap::new();
        let mut groups: Vec<Sides> = Vec::new();
        let too_large = |_| PyMemoryError::new_err("payment competition");
        positions.try_reserve(rows.len()).map_err(too_large)?;
        groups.try_reserve(rows.len()).map_err(too_large)?;
        for (i, (scope, book, payer, payee, currency)) in rows.into_iter().enumerate() {
            let (Some(from), Some(to)) = (
                payer.and_then(issuing_number),
                payee.and_then(issuing_number),
            ) else {
                continue;
            };
            if from == to {
                continue;
            }
            let slot = positions
                .entry((scope, from, to, currency))
                .or_insert_with(|| {
                    groups.push((Vec::new(), Vec::new()));
                    groups.len() - 1
                });
            let (books, orders) = &mut groups[*slot];
            let side = if book { books } else { orders };
            side.try_reserve(1).map_err(too_large)?;
            side.push(i);
        }
        groups.retain(|(left, right)| !left.is_empty() && !right.is_empty());
        Ok(groups)
    })
}

pub(super) fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(alipay_holder, m)?)?;
    m.add_function(wrap_pyfunction!(same_alipay_ends, m)?)?;
    m.add_function(wrap_pyfunction!(alipay_competition, m)?)?;
    m.add_function(wrap_pyfunction!(wallet_state, m)?)?;
    m.add_function(wrap_pyfunction!(wallet_move, m)?)?;
    Ok(())
}
