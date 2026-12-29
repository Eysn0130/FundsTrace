//! Work in integer vertex/edge positions. Reverse reachability is exhaustive;
//! only the public neighbour and search budgets limit the forward traversal.
use super::*;
use std::collections::VecDeque;

type When = (i64, bool, i64, i64);
const LAST: When = (i64::MAX, false, 0, 0);
fn when(f: &Flow) -> When {
    if !f.timed() {
        return (i64::MIN, false, 0, 0);
    }
    let day = f.clock.div_euclid(DAY);
    let second = f.clock.rem_euclid(DAY) / 1_000_000;
    let fraction = f.clock.rem_euclid(1_000_000);
    // UTC strings have 'T' rather than a space, and 'Z' after a
    // whole second. A fractional part sorts before that final Z.
    (
        day,
        f.zoned(),
        second,
        if f.zoned() && fraction == 0 {
            1_000_000
        } else {
            fraction
        },
    )
}

type Route = (Vec<Pos>, Vec<String>, Vec<String>);
pub(super) type ResultSet = (Vec<Route>, bool, u64, u64, bool, bool, bool);
type Rank = (bool, When, i128, u64);
type Edge = (Key, Pos);

#[derive(Default)]
struct Graph {
    outgoing: HashMap<Key, Vec<Edge>>,
    incoming: HashMap<Key, Vec<Key>>,
    names: HashMap<Key, Key>,
}

impl AnalysisBook {
    fn graph(&self, unit: Option<Key>) -> Graph {
        let mut graph = Graph::default();
        for (index, f) in self.rows.iter().enumerate() {
            if unit.is_some_and(|u| u != f.unit || f.cents < 0) {
                continue;
            }
            let mut ends = (f.payer, f.payee);
            if let Some(&(leaf, label)) = self.leaves.get(&f.id) {
                graph.names.entry(leaf).or_insert(label);
                if f.payer == 0 {
                    ends.0 = leaf
                } else {
                    ends.1 = leaf
                }
            }
            let others = self.also.get(&f.id).into_iter().flatten().copied();
            for (a, b) in std::iter::once(ends).chain(others) {
                if a == 0 || b == 0 {
                    continue;
                }
                let first = graph.names.entry(a).or_default();
                if *first == 0 {
                    *first = f.payer_name
                }
                let last = graph.names.entry(b).or_default();
                if *last == 0 {
                    *last = f.payee_name
                }
                if unit.is_some() {
                    graph.outgoing.entry(a).or_default().push((b, index as Pos));
                    graph.incoming.entry(b).or_default().push(a);
                }
            }
        }
        graph
    }

    pub(super) fn names(&self, tokens: &[String]) -> Vec<String> {
        let graph = self.graph(None);
        tokens
            .iter()
            .map(|token| {
                self.words
                    .id(token)
                    .and_then(|key| graph.names.get(&key))
                    .map(|&k| self.words.get(k).to_owned())
                    .unwrap_or_default()
            })
            .collect()
    }

    pub(super) fn routes(
        &self,
        unit: Key,
        sources: Vec<Key>,
        dest: HashSet<Key>,
        time: bool,
        limits: (usize, usize, usize, u64),
    ) -> ResultSet {
        let (max_hops, maximum, neighbors, budget) = limits;
        let mut graph = self.graph(Some(unit));
        let mut reachable = dest.clone();
        let mut queue: VecDeque<_> = dest.iter().copied().collect();
        while let Some(v) = queue.pop_front() {
            for &u in graph.incoming.get(&v).into_iter().flatten() {
                if reachable.insert(u) {
                    queue.push_back(u);
                }
            }
        }
        drop(graph.incoming);
        let mut sources: Vec<_> = sources
            .into_iter()
            .filter(|v| reachable.contains(v))
            .collect();
        let reached = !sources.is_empty();
        if time {
            sources.sort_by_cached_key(|k| {
                graph
                    .outgoing
                    .get(k)
                    .into_iter()
                    .flatten()
                    .filter(|e| reachable.contains(&e.0))
                    .map(|e| when(self.at(e.1)))
                    .min()
                    .unwrap_or(LAST)
            });
        }
        let mut choices = HashMap::<Key, Vec<Edge>>::new();
        let mut steps = 0;
        let mut considered = 0;
        let mut exhausted = false;
        let mut pruned = false;
        let mut limited = false;
        let mut best: Vec<(Rank, Vec<Key>, Vec<Pos>)> = vec![];
        let mut path: Vec<Pos> = vec![];
        let mut nodes = vec![];
        let mut offsets = vec![];
        let mut total = 0i128;
        'start: for src in sources {
            nodes.push(src);
            offsets.push(0);
            while let Some(&key) = nodes.last() {
                let arrived = !path.is_empty() && dest.contains(&key);
                if arrived {
                    considered += 1;
                    let first = self.at(path[0]);
                    let rank = if time {
                        let continuous = path.iter().all(|&p| self.at(p).timed())
                            && path.windows(2).enumerate().all(|(i, p)| {
                                self.relation(p[0], p[1], nodes[i + 1]) == Some(Ordering::Less)
                            });
                        (
                            !continuous,
                            if first.timed() { when(first) } else { LAST },
                            -total,
                            considered,
                        )
                    } else {
                        (false, LAST, -total, considered)
                    };
                    let at = best.partition_point(|value| value.0 < rank);
                    if at < maximum {
                        best.insert(at, (rank, nodes.clone(), path.clone()));
                    }
                    if best.len() > maximum {
                        best.pop();
                    }
                    limited |= considered > maximum as u64;
                }
                if !arrived && path.len() < max_hops {
                    let list = choices.entry(key).or_insert_with(|| {
                        let mut direct = vec![];
                        let mut other = vec![];
                        for edge in graph.outgoing.remove(&key).unwrap_or_default() {
                            if !reachable.contains(&edge.0) {
                                continue;
                            }
                            if dest.contains(&edge.0) {
                                direct.push(edge)
                            } else {
                                other.push(edge)
                            }
                        }
                        let rank = |&(_, pos): &Edge| {
                            let f = self.at(pos);
                            (if time { when(f) } else { LAST }, -f.cents)
                        };
                        other.sort_by_key(rank);
                        pruned |= other.len() > neighbors;
                        direct.extend(other.into_iter().take(neighbors));
                        if time {
                            direct.sort_by_key(rank)
                        }
                        direct
                    });
                    let at = offsets.last_mut().unwrap();
                    if let Some(&(next, pos)) = list.get(*at) {
                        if steps >= budget {
                            exhausted = true;
                            break 'start;
                        }
                        *at += 1;
                        steps += 1;
                        if nodes.contains(&next) {
                            continue;
                        }
                        total += i128::from(self.at(pos).cents);
                        path.push(pos);
                        nodes.push(next);
                        offsets.push(0);
                        continue;
                    }
                }
                nodes.pop();
                offsets.pop();
                if let Some(pos) = path.pop() {
                    total -= i128::from(self.at(pos).cents);
                }
            }
        }
        let labels = |keys: &[Key]| keys.iter().map(|&k| self.words.get(k).to_owned()).collect();
        let routes = best
            .into_iter()
            .map(|(_, ks, es)| {
                let names: Vec<_> = ks
                    .iter()
                    .map(|k| graph.names.get(k).copied().unwrap_or(0))
                    .collect();
                (es, labels(&ks), labels(&names))
            })
            .collect();
        (
            routes, reached, steps, considered, exhausted, pruned, limited,
        )
    }
}
