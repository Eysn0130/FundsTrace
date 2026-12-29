//! Bounded chronological search. Preserve the existing traversal order,
//! including visits that the timing rule subsequently rejects, so "steps"
//! and the completeness flags describe exactly the same search.
use super::*;
use std::collections::VecDeque;

#[derive(Default)]
struct Vertex {
    incoming: bool,
    outgoing: Vec<Pos>,
    total: i128,
    name: Key,
}
#[derive(Clone, Copy)]
struct Span {
    latest_start: i64,
    earliest_end: i64,
    earliest_start: i64,
    latest_end: i64,
}
impl Span {
    fn widen(previous: Option<Span>, f: &Flow) -> Self {
        let start = f.clock;
        let end = start + if f.dated() { DAY } else { 0 };
        if let Some(span) = previous {
            Self {
                latest_start: span.latest_start.max(start),
                earliest_end: span.earliest_end.min(end),
                earliest_start: span.earliest_start.min(start),
                latest_end: span.latest_end.max(end),
            }
        } else {
            Self {
                latest_start: start,
                earliest_end: end,
                earliest_start: start,
                latest_end: end,
            }
        }
    }
    fn shortest(self) -> i64 {
        (self.latest_start - self.earliest_end).max(0)
    }
    fn longest(self) -> i64 {
        self.latest_end - self.earliest_start
    }
}

struct Winner {
    path: Vec<Pos>,
    total: i128,
    span: Span,
}
impl Winner {
    fn rank(&self, other: &Self, book: &AnalysisBook) -> Ordering {
        // Every single leg is DECIMAL(18,2). The cross products fit i128.
        // The reference ranks at precision 50, larger than either product.
        let score = |r: &Self| {
            let first = book.at(r.path[0]).cents;
            let last = book.at(*r.path.last().unwrap()).cents;
            (
                first == 0,
                i128::from((first - last).abs()),
                i128::from(first),
            )
        };
        let (a, x, y) = score(self);
        let (b, s, t) = score(other);
        a.cmp(&b)
            .then_with(|| (x * t).cmp(&(s * y)))
            .then_with(|| other.total.cmp(&self.total))
            .then_with(|| {
                self.path
                    .iter()
                    .map(|&p| book.at(p).id)
                    .cmp(other.path.iter().map(|&p| book.at(p).id))
            })
    }
}

type Store = HashMap<Vec<Key>, Winner>;

fn keep(
    book: &AnalysisBook,
    store: &mut Store,
    key: Vec<Key>,
    winner: Winner,
    maximum: usize,
) -> bool {
    if let Some(prev) = store.get_mut(&key) {
        if winner.rank(prev, book) == Ordering::Less {
            *prev = winner;
        }
        return false;
    }
    if maximum == 0 {
        return true;
    }
    let limited = store.len() >= maximum;
    if limited {
        let (worst, value) = store.iter().max_by(|a, b| a.1.rank(b.1, book)).unwrap();
        if winner.rank(value, book) != Ordering::Less {
            return true;
        }
        let old = worst.clone();
        store.remove(&old);
    }
    store.insert(key, winner);
    limited
}

fn distances(
    book: &AnalysisBook,
    starts: &HashSet<Key>,
    adjacency: &HashMap<Key, Vertex>,
    eligible: &HashSet<Key>,
    max_len: usize,
    reverse: bool,
) -> HashMap<Key, usize> {
    let mut incoming: HashMap<Key, Vec<Key>> = HashMap::new();
    if reverse {
        for key in eligible {
            for &pos in &adjacency[key].outgoing {
                let target = book.at(pos).payee;
                if eligible.contains(&target) {
                    incoming.entry(target).or_default().push(*key)
                }
            }
        }
    }
    let mut out: HashMap<_, _> = starts.iter().map(|&k| (k, 0)).collect();
    let mut queue: VecDeque<_> = starts.iter().copied().collect();
    while let Some(u) = queue.pop_front() {
        let dist = out[&u] + 1;
        if dist >= max_len {
            continue;
        }
        let mut add = |v| {
            if eligible.contains(&v) && !out.contains_key(&v) {
                out.insert(v, dist);
                queue.push_back(v);
            }
        };
        if reverse {
            if let Some(neighbors) = incoming.get(&u) {
                for &v in neighbors {
                    add(v)
                }
            }
        } else {
            for &p in &adjacency[&u].outgoing {
                add(book.at(p).payee)
            }
        }
    }
    out
}

struct Frame {
    node: Key,
    edge: usize,
    total: i128,
    span: Option<Span>,
    touches: bool,
}

pub(super) type Path = (Vec<Pos>, Vec<String>, i64, i64);
pub(super) type ResultSet = (Vec<Path>, Vec<Path>, u64, u64, bool, bool, bool);
pub(super) struct Options {
    pub unit: Key,
    pub utc: bool,
    pub max_len: usize,
    pub maximum: usize,
    pub minimum: i128,
    pub days: i64,
    pub budget: u64,
    pub top: usize,
    pub selected: Option<HashSet<Key>>,
}

impl AnalysisBook {
    pub(super) fn cycle_search(&self, options: Options) -> PyResult<ResultSet> {
        let Options {
            unit,
            utc,
            max_len,
            maximum,
            minimum,
            days,
            budget,
            top,
            selected,
        } = options;
        let window = days.checked_mul(DAY).ok_or_else(invalid)?;
        let mut graph = HashMap::<Key, Vertex>::new();
        let mut starts = Vec::new();
        for (pos, f) in self.rows.iter().enumerate() {
            if f.unit != unit || f.zoned() != utc || !f.eligible() {
                continue;
            }
            let a = graph.entry(f.payer).or_default();
            if a.outgoing.is_empty() {
                starts.push(f.payer)
            }
            a.outgoing.try_reserve(1).map_err(|_| overflow())?;
            a.outgoing.push(pos as Pos);
            a.total += i128::from(f.cents);
            if a.name == 0 {
                a.name = f.payer_name
            }
            let b = graph.entry(f.payee).or_default();
            if b.name == 0 {
                b.name = f.payee_name
            }
            b.incoming = true;
        }
        starts.retain(|k| graph[k].incoming && graph[k].total > 0);
        starts.sort_by_key(|k| -graph[k].total);
        let mut eligible: HashSet<_> = starts.iter().copied().collect();
        let mut reach = HashMap::new();
        let mut pruned = false;
        if let Some(set) = selected.as_ref() {
            let initial = set.intersection(&eligible).copied().collect();
            let forward = distances(self, &initial, &graph, &eligible, max_len, false);
            reach = distances(self, &initial, &graph, &eligible, max_len, true);
            eligible.retain(|key| forward.contains_key(key) && reach.contains_key(key));
            starts.retain(|k| eligible.contains(k));
            starts.sort_by_cached_key(|k| {
                graph[k]
                    .outgoing
                    .iter()
                    .map(|&p| self.at(p))
                    .filter(|f| eligible.contains(&f.payee))
                    .map(|f| {
                        // ISO UTC uses a final Z; the decimal point sorts before Z.
                        if utc && f.clock.rem_euclid(1_000_000) == 0 {
                            f.clock + 999_999
                        } else {
                            f.clock - i64::from(utc)
                        }
                    })
                    .min()
                    .unwrap_or(i64::MAX)
            });
        } else {
            pruned = starts.len() > top;
            starts.truncate(top);
        }
        for node in &eligible {
            graph
                .get_mut(node)
                .unwrap()
                .outgoing
                .retain(|&p| eligible.contains(&self.at(p).payee));
        }
        let mut within = Store::new();
        let mut possible = Store::new();
        let mut definite = HashSet::new();
        let mut steps = 0;
        let mut matches = 0;
        let mut limited = false;
        let mut exhausted = false;
        let chosen = |key| selected.as_ref().is_none_or(|s| s.contains(&key));
        let mut path = Vec::<Pos>::new();
        let mut stack = Vec::new();
        'starts: for start in starts {
            stack.push(Frame {
                node: start,
                edge: 0,
                span: None,
                total: 0,
                touches: chosen(start),
            });
            while let Some(frame) = stack.last() {
                let depth = stack.len();
                let node = frame.node;
                let touches = frame.touches;
                let edges = &graph[&node].outgoing;
                if frame.edge == edges.len() || (!touches && reach[&node] + depth > max_len) {
                    stack.pop();
                    path.pop();
                    continue;
                }
                if steps >= budget {
                    exhausted = true;
                    break 'starts;
                }
                steps += 1;
                let pos = edges[frame.edge];
                let f = self.at(pos);
                let target = f.payee;
                let total = frame.total + i128::from(f.cents);
                let span = Span::widen(frame.span, f);
                stack.last_mut().unwrap().edge += 1;
                if span.shortest() > window
                    || path.last().is_some_and(|&previous| {
                        self.relation(previous, pos, node) == Some(Ordering::Greater)
                    })
                {
                    continue;
                }
                if target == start && depth >= 2 {
                    if !touches
                        || total < minimum
                        || self.relation(path[0], pos, start) == Some(Ordering::Greater)
                    {
                        continue;
                    }
                    matches += 1;
                    // A rotation-invariant key only. The displayed order is
                    // the chronological path, never the order of interned IDs.
                    let mut key: Vec<_> = stack.iter().map(|frame| frame.node).collect();
                    let first = key.iter().enumerate().min_by_key(|(_, k)| *k).unwrap().0;
                    key.rotate_left(first);
                    let certain = span.longest() <= window;
                    if !certain && definite.contains(&key) {
                        continue;
                    }
                    let mut cycle = path.clone();
                    cycle.push(pos);
                    let winner = Winner {
                        path: cycle,
                        total,
                        span,
                    };
                    if certain {
                        definite.insert(key.clone());
                        possible.remove(&key);
                        limited |= keep(self, &mut within, key, winner, maximum);
                    } else {
                        limited |= keep(self, &mut possible, key, winner, maximum);
                    }
                } else if depth < max_len && !stack.iter().any(|item| item.node == target) {
                    path.push(pos);
                    stack.push(Frame {
                        node: target,
                        edge: 0,
                        total,
                        span: Some(span),
                        touches: touches || chosen(target),
                    });
                }
            }
        }
        let finish = |store: Store| {
            let mut choices: Vec<_> = store.into_values().collect();
            choices.sort_unstable_by(|a, b| a.rank(b, self));
            choices
                .into_iter()
                .map(|w| {
                    let names = w
                        .path
                        .iter()
                        .map(|&p| {
                            let k = self.at(p).payer;
                            let label = graph[&k].name;
                            self.words
                                .get(if label == 0 { k } else { label })
                                .to_owned()
                        })
                        .collect();
                    (w.path, names, w.span.shortest(), w.span.longest())
                })
                .collect()
        };
        Ok((
            finish(within),
            finish(possible),
            steps,
            matches,
            exhausted,
            pruned,
            limited,
        ))
    }
}
