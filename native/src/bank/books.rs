//! The complete chronology on the original and the normalized scopes.
//! A copied physical record does not add a posting. For the single-posting
//! proof its several source positions still make the timestamp non-unique.
use super::*;

#[derive(Clone, Copy, Debug, PartialEq)]
pub(super) enum Prior {
    Unlocated,
    Mixed,
    Tied,
    Missing,
    BeforeTied,
    One(Pos),
}

#[derive(Default)]
pub(super) struct Books {
    pub pair: Vec<Pos>,
    pub single: Vec<Prior>,
    pub backed: HashSet<i64>,
    pub aliases: HashMap<Pos, Pos>,
}

type Scope = (Key, u32, Key, Key, Key);
fn scope(r: &Record, e: &Entry, normalized: bool) -> Scope {
    (
        r.member,
        e.header,
        e.currency,
        if normalized { e.own } else { e.fields.own },
        if normalized { e.card } else { e.fields.card },
    )
}

pub(super) fn build(j: &Journal) -> PyResult<Books> {
    let mut all = Books::default();
    all.pair
        .try_reserve_exact(j.rows.len())
        .map_err(|_| memory())?;
    all.single
        .try_reserve_exact(j.rows.len())
        .map_err(|_| memory())?;
    all.pair.resize(j.rows.len(), ABSENT);
    all.single.resize(j.rows.len(), Prior::Missing);
    let mut primary: Vec<_> = (0..j.rows.len() as Pos)
        .filter(|&p| j.record(p).entry != ABSENT)
        .collect();
    let lookup = |p: Pos| {
        let row = j.record(p);
        (row, j.entry(row).unwrap())
    };
    let original = |p: Pos| {
        let (r, e) = lookup(p);
        scope(r, e, false)
    };
    primary.sort_by_key(|&p| (original(p), j.record(p).line));
    let mut representatives = vec![];
    let mut copies = Vec::new();
    let mut multi = HashSet::new();
    let mut i = 0;
    while i < primary.len() {
        let k = original(primary[i]);
        let mut seen = HashMap::new();
        let mut first_line = None;
        while i < primary.len() && original(primary[i]) == k {
            let p = primary[i];
            i += 1;
            let (r, e) = lookup(p);
            let is_flow = r.flow != NO_ID;
            if is_flow {
                all.backed.insert(r.flow);
            }
            let id = if is_flow { r.flow } else { r.no };
            let fact = if is_flow { Some(e.fields) } else { None };
            let first = *seen.entry((is_flow, id, fact)).or_insert(p);
            if first != p {
                copies.push((p, first));
                if r.line != j.record(first).line {
                    multi.insert(first);
                }
                continue;
            }
            if let Some((line, slot)) = first_line {
                if line == r.line {
                    all.aliases.insert(p, slot);
                } else {
                    first_line = Some((r.line, p));
                }
            } else {
                first_line = Some((r.line, p));
            }
            representatives.push(p);
        }
    }
    drop(primary);
    for normalized in [false, true] {
        let sort_key = |p: Pos| {
            let (r, e) = lookup(p);
            (scope(r, e, normalized), e.stamp())
        };
        representatives.sort_unstable_by_key(|&p| sort_key(p));
        let mut at = 0;
        while at < representatives.len() {
            let first = at;
            let (k, _) = sort_key(representatives[first]);
            let mut unlocated = j.unlocated.contains(&k.0);
            let mut zones = 0u8;
            while at < representatives.len() && sort_key(representatives[at]).0 == k {
                let (_, e) = lookup(representatives[at]);
                zones |= if e.utc == NO_TIME { 1 } else { 2 };
                unlocated |= if normalized {
                    e.stamp() == NO_TIME
                } else {
                    e.context || e.wall == NO_TIME
                };
                at += 1;
            }
            if unlocated || zones == 3 {
                if normalized {
                    for &p in &representatives[first..at] {
                        all.single[p as usize] = if zones == 3 {
                            Prior::Mixed
                        } else {
                            Prior::Unlocated
                        };
                    }
                }
                continue;
            }
            let mut prior = Prior::Missing;
            let mut start = first;
            while start < at {
                let p = representatives[start];
                let stamp = sort_key(p).1;
                let mut next = start + 1;
                while next < at && sort_key(representatives[next]).1 == stamp {
                    next += 1;
                }
                let unique = next == start + 1 && (!normalized || !multi.contains(&p));
                if normalized {
                    for &index in &representatives[start..next] {
                        all.single[index as usize] = if unique { prior } else { Prior::Tied };
                    }
                } else if let (true, Prior::One(previous)) = (unique, prior) {
                    all.pair[p as usize] = previous;
                }
                prior = if unique {
                    Prior::One(p)
                } else {
                    Prior::BeforeTied
                };
                start = next;
            }
        }
    }
    for (duplicate, first) in copies {
        all.pair[duplicate as usize] = all.pair[first as usize];
        all.single[duplicate as usize] = all.single[first as usize];
    }
    Ok(all)
}
