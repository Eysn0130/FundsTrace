//! Whole-process CPU admission for the opt-in v4 comparison. There is no model
//! or outcome input. Both placements admit exactly four CPUs before launch.
use ft25_runtime::{require, Checked};
use serde::Serialize;
use std::{
    collections::{BTreeMap, BTreeSet},
    fs,
    path::Path,
};

pub const WIDTH: usize = 4;

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Policy {
    Packed,
    Spread,
}

impl Policy {
    pub fn parse(s: &str) -> Checked<Self> {
        match s {
            "packed" => Ok(Self::Packed),
            "spread" => Ok(Self::Spread),
            _ => Err("policy"),
        }
    }
    pub fn name(self) -> &'static str {
        match self {
            Self::Packed => "packed",
            Self::Spread => "spread",
        }
    }
}

#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Layout {
    pub policy: Policy,
    pub allowed: Vec<usize>,
    pub domains: Vec<Vec<usize>>,
    pub mask: Vec<usize>,
}

fn index(s: &str) -> Checked<usize> {
    require(
        !s.is_empty() && s.as_bytes().iter().all(u8::is_ascii_digit),
        "index",
    )?;
    let i = s.parse().map_err(|_| "cpu")?;
    require(i < libc::CPU_SETSIZE as usize, "range")?;
    Ok(i)
}

pub fn parse_list(raw: &str) -> Checked<Vec<usize>> {
    let mut out = Vec::new();
    for part in raw.trim().split(',') {
        let (start, end) = part.split_once('-').unwrap_or((part, part));
        let (a, b) = (index(start)?, index(end)?);
        require(a <= b && out.last().is_none_or(|p| *p < a), "overlap")?;
        out.extend(a..=b);
    }
    Ok(out)
}

impl Layout {
    pub fn read(cpus: &[usize], policy: Policy) -> Checked<Self> {
        let mut sharing = BTreeMap::new();
        for &cpu in cpus {
            let path = Path::new("/sys/devices/system/cpu").join(format!("cpu{cpu}/cache/index2"));
            let field = |key: &str| fs::read_to_string(path.join(key)).map_err(|_| "cache");
            require(
                field("level")?.trim() == "2" && field("type")?.trim() == "Unified",
                "cache_type",
            )?;
            sharing.insert(cpu, parse_list(&field("shared_cpu_list")?)?);
        }
        Self::new(cpus, &sharing, policy)
    }

    fn new(cpus: &[usize], sharing: &BTreeMap<usize, Vec<usize>>, policy: Policy) -> Checked<Self> {
        require(
            cpus.len() >= WIDTH
                && cpus.windows(2).all(|p| p[0] < p[1])
                && cpus.last().is_some_and(|v| *v < libc::CPU_SETSIZE as usize),
            "affinity",
        )?;
        let allowed: BTreeSet<_> = cpus.iter().copied().collect();
        let mut unique = BTreeSet::new();
        for id in cpus {
            let domain = sharing.get(id).ok_or("missing_cpu")?;
            require(
                domain.contains(id) && domain.windows(2).all(|w| w[0] < w[1]),
                "membership",
            )?;
            let mut effective = Vec::new();
            for cpu in domain {
                if allowed.contains(cpu) {
                    require(sharing.get(cpu) == Some(domain), "asymmetric")?;
                    effective.push(*cpu);
                }
            }
            unique.insert(effective);
        }
        let domains = unique.into_iter().collect::<Vec<_>>();
        require(
            domains.iter().map(Vec::len).sum::<usize>() == cpus.len(),
            "partition",
        )?;
        let mut mask = Vec::with_capacity(WIDTH);
        match policy {
            Policy::Packed => mask.extend_from_slice(&cpus[..WIDTH]),
            Policy::Spread => {
                for offset in 0..WIDTH {
                    for group in &domains {
                        if mask.len() == WIDTH {
                            break;
                        }
                        if let Some(id) = group.get(offset) {
                            mask.push(*id);
                        }
                    }
                }
                mask.sort_unstable();
            }
        }
        require(
            mask.len() == WIDTH
                && mask.windows(2).all(|a| a[0] < a[1])
                && mask.iter().all(|x| allowed.contains(x)),
            "width",
        )?;
        Ok(Self {
            policy,
            allowed: cpus.to_vec(),
            domains,
            mask,
        })
    }

    pub fn occupied(&self) -> usize {
        self.domains
            .iter()
            .filter(|d| d.iter().any(|cpu| self.mask.contains(cpu)))
            .count()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn groups(sets: &[&[usize]]) -> BTreeMap<usize, Vec<usize>> {
        sets.iter()
            .flat_map(|s| s.iter().map(|x| (*x, s.to_vec())))
            .collect()
    }

    #[test]
    fn equal_width_across_live_shape() {
        let mapping = groups(&[&[0, 1], &[2, 3], &[4]]);
        let cpus = [0, 1, 2, 3, 4];
        let a = Layout::new(&cpus, &mapping, Policy::Packed).unwrap();
        let b = Layout::new(&cpus, &mapping, Policy::Spread).unwrap();
        assert_eq!(a.mask, [0, 1, 2, 3]);
        assert_eq!(b.mask, [0, 1, 2, 4]);
        assert_eq!((a.occupied(), b.occupied()), (2, 3));
    }
    #[test]
    fn never_add_excluded_cpu() {
        let mapping = groups(&[&[0, 1, 2], &[3, 4, 5], &[6, 7, 8]]);
        let a = Layout::new(&[1, 2, 4, 5, 7], &mapping, Policy::Spread).unwrap();
        assert_eq!(a.mask, [1, 2, 4, 7]);
        assert_eq!(a.domains, vec![vec![1, 2], vec![4, 5], vec![7]]);
    }
    #[test]
    fn separate_cache_and_cpu_constraints() {
        for n in WIDTH..=32 {
            let ids = (0..n).collect::<Vec<_>>();
            let mapping = groups(&[&ids]);
            let a = Layout::new(&ids, &mapping, Policy::Spread).unwrap();
            assert_eq!(a.mask, ids[..WIDTH]);
            assert_eq!(a.occupied(), 1);
            let chunks = ids.chunks(2).collect::<Vec<_>>();
            let mapping = groups(&chunks);
            let b = Layout::new(&ids, &mapping, Policy::Spread).unwrap();
            assert_eq!(b.occupied(), chunks.len().min(WIDTH));
        }
    }
    #[test]
    fn malformed_topology_refused() {
        let mut mapping = groups(&[&[0, 1], &[2, 3]]);
        for invalid in [&[0usize, 1, 2][..], &[0, 0, 1, 2], &[0, 1, 2, 4]] {
            assert!(Layout::new(invalid, &mapping, Policy::Spread).is_err());
        }
        mapping.insert(1, vec![1]);
        assert!(Layout::new(&[0, 1, 2, 3], &mapping, Policy::Packed).is_err());
    }
    #[test]
    fn cpu_lists_fail_closed() {
        assert_eq!(parse_list("0-2,5,9-10\n").unwrap(), [0, 1, 2, 5, 9, 10]);
        for invalid in [
            "", "-1", "+3", "2,1", "2-1", "1,1", "2-4,4-6", "0,", "0-65535", "1 --3",
        ] {
            assert!(parse_list(invalid).is_err());
        }
        assert!(Policy::parse("auto").is_err());
    }
}
