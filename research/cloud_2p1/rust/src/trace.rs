use super::*;

const HEADER: &str =
    "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要";

pub(super) fn check(source: &Source, ids: &[String], manifest: &[String]) -> Check<Value> {
    let rows = source.rows(HEADER)?;
    if !(3..=25).contains(&rows.len())
        || ids.len() != rows.len() - 1
        || ids != manifest
        || ids.iter().any(|s| !key(s))
        || ids.iter().collect::<BTreeSet<_>>().len() != ids.len()
    {
        return Err("manifest");
    }
    let own = rows[0][1];
    let cur = rows[0][7];
    if !key(own) || !currency(cur) {
        return Err("holder");
    }
    let mut t = 0;
    let mut balance = 0;
    let mut amounts = Vec::new();
    let mut names = BTreeMap::new();
    let mut opening = 0;
    for (i, r) in rows.iter().enumerate() {
        let time = clock(r[0])?;
        if time <= t {
            return Err("order");
        }
        if (i == 1 && time / 86400 <= t / 86400) || (i > 1 && time / 86400 != t / 86400) {
            return Err("window");
        }
        t = time;
        if r[1] != own
            || !key(r[3])
            || r[3] == own
            || r[7] != cur
            || r[9] != "转账"
            || r[5] != (if i == 1 { "进" } else { "出" })
        {
            return Err("ledger_scope");
        }
        for (account, title) in [(own, r[2]), (r[3], r[4])] {
            if title.is_empty()
                || names
                    .insert(account, title)
                    .is_some_and(|previous| previous != title)
            {
                return Err("unproved_peer");
            }
        }
        let a = amount(r[6])?;
        let after = cents(r[8])?;
        if i == 0 {
            opening = after;
        } else {
            if balance + (if i == 1 { a } else { -a }) != after {
                return Err("balance_contradiction");
            }
            amounts.push(a);
        }
        balance = after;
    }
    let credit = amounts[0];
    let paid = amounts[1..].iter().sum::<i128>();
    let limits = |n: i128| [money((n - opening).max(0)), money(n.min(credit))];
    let joint = limits(paid);
    // With earlier money, one larger debit clearing the account has just
    // one possible contribution from the credit. Preserve the gross debit
    // separately: the proof is for the share, never for the whole debit.
    let cleared = opening > 0 && amounts.len() == 2 && balance == 0 && paid == opening + credit;
    let draw = (opening == 0 && paid <= credit) || cleared;
    let targets:Vec<_>=amounts[1..].iter().enumerate().map(|(n,amount)|
        json!({"id":ids[n+1],"row":n+4,"amount":money(*amount),"bounds":limits(*amount)})).collect();
    let mut proof = json!({"kind":if draw{"destination"}else{"range"},"currency":cur,"joint":joint,
        "opening":money(opening),"anchor":ids[0],"targets":targets});
    if cleared {
        proof["basis"] = json!("balance_cleared");
    }
    Ok(proof)
}
