use super::*;

const HEADER: &str = "交易时间,交易金额,本账借贷标记,余额,本方账号,币种,交易前账面余额";

struct Posting {
    row: usize,
    stamp: i64,
    before: i128,
    after: i128,
    step: i128,
}

pub(super) fn check(source: &Source) -> Check<Value> {
    let rows = source.rows(HEADER)?;
    let mut books: BTreeMap<(&str, &str), Vec<Posting>> = BTreeMap::new();
    let mut totals: BTreeMap<&str, i128> = BTreeMap::new();
    for (i, r) in rows.iter().enumerate() {
        if !key(r[4]) || !currency(r[5]) {
            return Err("account_or_currency");
        }
        let value = amount(r[1])?;
        let step = match r[2] {
            "贷" => value,
            "借" => -value,
            _ => return Err("sign"),
        };
        let before = cents(r[6])?;
        let after = cents(r[3])?;
        if before + step != after {
            return Err("contradiction");
        }
        *totals.entry(r[5]).or_default() += value;
        books.entry((r[4], r[5])).or_default().push(Posting {
            row: i + 2,
            stamp: clock(r[0])?,
            before,
            after,
            step,
        });
    }
    let mut chains = Vec::new();
    for ((_, cur), mut stream) in books {
        if stream.len() < 3 {
            return Err("short_partition");
        }
        let physical: Vec<_> = stream.iter().map(|p| p.row).collect();
        if stream[0].stamp > stream[1].stamp {
            stream.reverse();
        }
        let mut up = false;
        let mut down = false;
        for pair in stream.windows(2) {
            if pair[0].stamp >= pair[1].stamp || pair[0].after != pair[1].before {
                return Err("broken_chain");
            }
            up |= pair[1].step > 0;
            down |= pair[1].step < 0;
        }
        if !up || !down {
            return Err("one_direction");
        }
        chains.push(json!({"currency":cur,"physical":physical,"owner_at":physical[0]}));
    }
    let totals: BTreeMap<_, _> = totals.into_iter().map(|(c, n)| (c, money(n))).collect();
    Ok(json!({"field":"direction","column":3,"rows":rows.len(),"chains":chains,"totals":totals}))
}
