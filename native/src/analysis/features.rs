//! Integer feature reduction. Do not retain a Python list of the amounts
//! of every account. Z scores remain in the reference decimal reducer.
use super::*;

#[derive(Default)]
struct Feature {
    count: u64,
    total: i128,
    night: u64,
    round: u64,
    peers: u64,
    name: Key,
}

pub(super) type Profile = (String, String, u64, i128, u64, u64, u64);

impl AnalysisBook {
    pub(super) fn profiles(
        &self,
        unit: Key,
        selected: Option<HashSet<Key>>,
    ) -> PyResult<Vec<Profile>> {
        let mut counters: HashMap<Key, Feature> = HashMap::new();
        let mut accounts = Vec::new();
        let mut peers = Vec::new();
        for f in self.rows.iter().filter(|f| f.unit == unit && f.cents >= 0) {
            let hour = f.wall.rem_euclid(DAY) / 3_600_000_000;
            let night = f.wall != NONE && !f.dated() && !(6..22).contains(&hour);
            for (account, name, second) in [
                (f.payer, f.payer_name, false),
                (f.payee, f.payee_name, true),
            ] {
                if account == 0
                    || (second && f.payer == f.payee)
                    || selected.as_ref().is_some_and(|set| !set.contains(&account))
                {
                    continue;
                }
                let stats = counters.entry(account).or_insert_with(|| {
                    accounts.push(account);
                    Feature {
                        name,
                        ..Default::default()
                    }
                });
                stats.count += 1;
                stats.total += i128::from(f.cents);
                stats.night += u64::from(night);
                stats.round += u64::from(f.cents > 0 && f.cents % 1_000_000 == 0);
                let other = f.other(account);
                if other != 0 {
                    peers.try_reserve(1).map_err(|_| overflow())?;
                    peers.push((account, other));
                }
            }
        }
        peers.sort_unstable();
        peers.dedup();
        for (key, _) in peers {
            counters.get_mut(&key).unwrap().peers += 1;
        }
        Ok(accounts
            .into_iter()
            .map(|key| {
                let f = &counters[&key];
                (
                    self.words.get(key).to_owned(),
                    self.words.get(f.name).to_owned(),
                    f.count,
                    f.total,
                    f.night,
                    f.round,
                    f.peers,
                )
            })
            .collect())
    }

    pub(super) fn matching_totals(
        &self,
        unit: Key,
        keys: Vec<Key>,
        pending: HashSet<i64>,
    ) -> Vec<(String, Counts, Vec<i64>)> {
        let mut summaries: HashMap<Key, (Totals, Vec<i64>)> =
            keys.iter().map(|&k| (k, Default::default())).collect();
        for f in self.rows.iter().filter(|f| f.unit == unit) {
            for (key, other) in [(f.payer, false), (f.payee, true)] {
                if other && f.payer == f.payee {
                    continue;
                }
                if let Some((entry, ids)) = summaries.get_mut(&key) {
                    entry.add(*f);
                    if pending.contains(&f.id) || f.count > 1 {
                        ids.push(f.id);
                    }
                }
            }
        }
        keys.into_iter()
            .map(|k| {
                let (s, ids) = summaries.remove(&k).unwrap();
                (self.words.get(k).to_owned(), s.values(), ids)
            })
            .collect()
    }
}
