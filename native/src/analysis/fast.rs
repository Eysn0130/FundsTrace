//! Per-account, per-clock greedy matching. Equal timestamps without a
//! unique shared posting order can consume a whole debit group only.
use super::*;

pub(super) type Matches = (Vec<(String, Pos, Vec<Pos>)>, u64, u64);
pub(super) struct Options {
    pub unit: Key,
    pub utc: bool,
    pub minutes: i64,
    pub minimum: i128,
    pub maximum: usize,
    pub numerator: i128,
    pub denominator: i128,
    pub selected: Option<HashSet<Key>>,
    pub bounds: HashMap<i64, (i128, i128)>,
}
#[derive(Default)]
struct Activity {
    total: i128,
    credits: Vec<Pos>,
    debits: Vec<Pos>,
}

impl AnalysisBook {
    fn post_order(&self, ids: &mut [Pos], account: Key) -> bool {
        if ids.len() <= 1 {
            return true;
        }
        let mut entries = HashSet::new();
        let mut sequence = HashSet::new();
        let mut common = Vec::new();
        for (index, pos) in ids.iter().enumerate() {
            let Some(note) = self.orders.get(&(*pos, account)) else {
                return false;
            };
            if !entries.insert(note.entry) || !sequence.insert(&note.sequence) {
                return false;
            }
            if index == 0 {
                common.extend_from_slice(&note.scopes)
            } else {
                common.retain(|scope| note.scopes.contains(scope))
            }
            if common.is_empty() {
                return false;
            }
        }
        ids.sort_by(|&a, &b| self.orders[&(a, account)].compare(&self.orders[&(b, account)]));
        true
    }

    pub(super) fn fast_search(&self, options: Options) -> PyResult<Matches> {
        let Options {
            unit,
            utc,
            minutes,
            minimum,
            maximum,
            numerator,
            denominator,
            selected,
            bounds,
        } = options;
        if numerator < 0
            || denominator <= 0
            || numerator > denominator
            || denominator > 10i128.pow(19)
        {
            return Err(invalid());
        }
        let window = minutes.checked_mul(60_000_000).ok_or_else(invalid)?;
        let mut activity = HashMap::<Key, Activity>::new();
        let mut accounts = vec![];
        let mut untimed = 0;
        let mut date_only = 0;
        for (pos, f) in self.rows.iter().enumerate() {
            if f.unit != unit || f.zoned() != utc || !f.eligible() || f.cents == 0 {
                continue;
            }
            let mut seen = false;
            let mut timed = false;
            let mut dated = false;
            // This order matters on equal incoming totals.
            for (account, credit) in [(f.payee, true), (f.payer, false)] {
                if selected
                    .as_ref()
                    .is_some_and(|keys| !keys.contains(&account))
                {
                    continue;
                }
                seen = true;
                let ledger = activity.entry(account).or_insert_with(|| {
                    accounts.push(account);
                    Activity::default()
                });
                if credit {
                    ledger.total += i128::from(f.cents);
                }
                let Some(stamp) = self.stamp(f, account) else {
                    continue;
                };
                if stamp.day {
                    dated = true;
                    continue;
                }
                timed = true;
                let target = if credit {
                    &mut ledger.credits
                } else {
                    &mut ledger.debits
                };
                target.try_reserve(1).map_err(|_| overflow())?;
                target.push(pos as Pos);
            }
            if seen && !timed {
                untimed += u64::from(f.count);
                if dated {
                    date_only += u64::from(f.count);
                }
            }
        }
        accounts.sort_by_key(|key| -activity[key].total);
        let mut matches = Vec::new();
        let mut used = vec![false; self.rows.len()];
        let mut chosen = Vec::new();
        'accounts: for account in accounts {
            if matches.len() >= maximum {
                break;
            }
            let Some(Activity {
                mut credits,
                mut debits,
                ..
            }) = activity.remove(&account)
            else {
                continue;
            };
            if credits.is_empty() || debits.is_empty() {
                continue;
            }
            let stamp = |p: Pos| {
                let time = self.stamp(self.at(p), account).unwrap();
                // "unqualified" precedes "utc".
                (time.utc, time.time)
            };
            credits.sort_by_key(|&p| stamp(p));
            debits.sort_by_key(|&p| stamp(p));
            let mut groups = Vec::new();
            let mut pos = 0;
            while pos < debits.len() {
                let at = stamp(debits[pos]);
                let mut next = pos + 1;
                while next < debits.len() && stamp(debits[next]) == at {
                    next += 1;
                }
                let ordered = self.post_order(&mut debits[pos..next], account);
                groups.push((at, pos, next, ordered));
                pos = next;
            }
            let mut index = 0;
            while index < credits.len() {
                let at = stamp(credits[index]);
                let start = index;
                index += 1;
                while index < credits.len() && stamp(credits[index]) == at {
                    index += 1;
                }
                if !self.post_order(&mut credits[start..index], account) {
                    continue;
                }
                let from = groups.partition_point(|g| g.0 < at);
                for &inflow in &credits[start..index] {
                    if matches.len() >= maximum {
                        break 'accounts;
                    }
                    let value = self.at(inflow).cents;
                    let amt = i128::from(value);
                    if amt < minimum || used[inflow as usize] {
                        continue;
                    }
                    let (floor, diff) = if let Some(&v) = bounds.get(&value) {
                        v
                    } else {
                        let diff = amt * numerator / denominator;
                        (amt - diff, diff)
                    };
                    let mut sum = 0i128;
                    chosen.clear();
                    for &(when, a, b, ordered) in &groups[from..] {
                        if when.0 != at.0 || when.1 - at.1 > window {
                            break;
                        }
                        for &p in &debits[a..b] {
                            if p == inflow
                                || used[p as usize]
                                || self.relation(inflow, p, account) != Some(Ordering::Less)
                            {
                                continue;
                            }
                            chosen.push(p);
                            sum += i128::from(self.at(p).cents);
                            if ordered && sum >= floor {
                                break;
                            }
                        }
                        if sum >= floor {
                            break;
                        }
                    }
                    if !chosen.is_empty() && (sum - amt).abs() <= diff {
                        used[inflow as usize] = true;
                        for &p in &chosen {
                            used[p as usize] = true;
                        }
                        matches.push((self.words.get(account).to_owned(), inflow, chosen.clone()));
                    }
                }
            }
        }
        matches.sort_by_key(|item| -self.at(item.1).cents);
        Ok((matches, untimed, date_only))
    }
}
