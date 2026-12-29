use super::*;

const HEADER: &str = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名,摘要";

fn owner(s: &str) -> bool {
    let Some(id) = s.strip_prefix("SYN-") else {
        return false;
    };
    id.as_bytes().first().is_some_and(u8::is_ascii_uppercase)
        && (id.len() == 1 || (id.len() == 6 && id.as_bytes()[1] == b'-' && key(&id[2..])))
}

/// The contract is specific to this invented clearing namespace.
/// Local serials, missing references and unrelated issuers confer no authority.
fn event(row: &Row<'_>) -> Check<u32> {
    let n = row[11].strip_prefix("SYN-REF-").ok_or("unscoped")?;
    if row[8..11] != ["SYN-BANK", "SYN-CLEAR", "SYN-PAY"]
        || !key(n)
        || n.len() != 6
        || row[7].strip_prefix("SYN-TX-") != Some(n)
        || row[14] != "转账"
    {
        return Err("issuer");
    }
    n.parse::<u32>().map_err(|_| "reference")
}

pub(super) fn check(sources: &[Source]) -> Check<Value> {
    if sources.len() != 2 || sources[0].sha256 == sources[1].sha256 {
        return Err("carriers");
    }
    let mut all = Vec::new();
    for (member, file) in sources.iter().enumerate() {
        for (n, r) in file.rows(HEADER)?.into_iter().enumerate() {
            if !(owner(r[1]) && owner(r[2]) && r[1] != r[2] && currency(r[6]))
                || r[12] != format!("Holder-{}", r[1])
                || r[13] != format!("Holder-{}", r[2])
            {
                return Err("identity_or_currency");
            }
            if !r[5].is_empty() {
                cents(r[5])?;
            }
            all.push(([member, n + 2], clock(r[0])?, amount(r[4])?, event(&r)?, r));
        }
    }
    let mut payers = all.iter().filter(|v| v.4[3] == "借");
    let (payer, start, value, issued, a) = payers.next().ok_or("payer")?;
    if payers.next().is_some() {
        return Err("multiple_debits");
    }
    let mut seen = BTreeSet::new();
    let mut chosen = None;
    let mut excluded = Vec::new();
    let mut credits = Vec::new();
    for (pos, when, amt, id, r) in &all {
        if pos == payer {
            continue;
        }
        if pos[0] == payer[0]
            || r[3] != "贷"
            || r[1] != a[2]
            || r[2] != a[1]
            || amt != value
            || r[6] != a[6]
            || !seen.insert(*id)
        {
            return Err("unresolved_rival");
        }
        credits.push((*when, r[5]));
        if id == issued {
            if !(0..=120).contains(&(when - start)) {
                return Err("order");
            }
            chosen = Some(*pos);
        } else {
            excluded.push(json!({"position":pos,"column":12,"basis":"distinct_issuer_event"}));
        }
    }
    let receiver = chosen.ok_or("no_matching_event")?;
    // The opposite book can omit its entire balance column. Partial information
    // or balances contradicting those postings are not a clean issuer witness.
    credits.sort_unstable();
    if credits.windows(2).any(|w| w[0].0 == w[1].0) {
        return Err("ambiguous_order");
    }
    if credits.iter().any(|(_, after)| !after.is_empty()) {
        let mut last = None;
        for (_, after) in credits {
            let post = cents(after)?;
            if post < *value || last.is_some_and(|prev: i128| prev + value != post) {
                return Err("credit_balance");
            }
            last = Some(post);
        }
    }
    let total = money(value * (all.len() - 1) as i128);
    Ok(
        json!({"payer":payer,"receiver":receiver,"excluded":excluded,"positions":all.len(),
        "currency":a[6],"amount":money(*value),"total":total}),
    )
}
