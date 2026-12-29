//! MiB policy simulation, never a hardware probe. No execution backend for GPU.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Backend {
    Cpu,
    Vulkan,
    Cuda124,
    Cuda135,
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Chassis {
    Laptop,
    Desktop,
    Unknown,
}

#[derive(Clone, Copy, Debug)]
pub struct Device {
    pub node: u32,
    pub chassis: Chassis,
    pub verified_discrete: bool,
    pub identity_matches: bool,
    pub fresh: bool,
    pub driver_verified: bool,
    pub vulkan_ok: bool,
    pub cuda124_ok: bool,
    pub cuda135_ok: bool,
    pub sm: u16,
    pub driver: u32,
    pub on_ac: bool,
    pub thermal_ok: bool,
    pub power_ok: bool,
    pub dedicated: u64,
    pub free: u64,
    pub budget: u64,
    pub used: u64,
    pub backend_free: u64,
    pub pending: u64,
    pub reserve: u64,
}

#[derive(Clone, Copy, Debug)]
pub struct Host {
    pub total: u64,
    pub available: u64,
    pub commit_free: u64,
    pub reserve: u64,
    pub held: bool,
}

impl Host {
    pub fn admits(self, resident: u64, commit: u64) -> bool {
        !self.held
            && self.available <= self.total
            && self.reserve > 0
            && self
                .available
                .checked_sub(self.reserve)
                .is_some_and(|v| v >= resident)
            && self
                .commit_free
                .checked_sub(self.reserve)
                .is_some_and(|v| v >= commit)
    }
}

#[derive(Clone, Copy, Debug)]
pub struct Profile {
    pub backend: Backend,
    pub layers: u16,
    pub slots: u16,
    pub physical_ctx: u32,
    pub host_mib: u64,
    pub commit_mib: u64,
    // Validated incremental bound includes graph, weights, staging, recurrent rows and KV.
    pub gpu_mib: u64,
    pub qualified: bool,
}

pub fn kv_mib(slots: u16, ctx: u32) -> Option<u64> {
    if slots == 0 || !matches!(ctx, 16384 | 32768) {
        return None;
    }
    Some(u64::from(slots) * u64::from(ctx) / 32)
}

impl Device {
    pub fn headroom(self, b: Backend) -> Option<u64> {
        if !self.verified_discrete
            || !self.identity_matches
            || !self.fresh
            || !self.driver_verified
            || !self.on_ac
            || !self.thermal_ok
            || !self.power_ok
            || self.chassis == Chassis::Unknown
            || self.free > self.dedicated
            || self.budget > self.dedicated
            || self.backend_free > self.dedicated
            || self.reserve == 0
        {
            return None;
        }
        let compatible = match b {
            Backend::Cpu => false,
            Backend::Vulkan => self.vulkan_ok,
            Backend::Cuda124 => self.cuda124_ok && self.driver >= 55178 && self.sm >= 61,
            Backend::Cuda135 => self.cuda135_ok && self.driver >= 58000 && self.sm >= 75,
        };
        if !compatible {
            return None;
        }
        self.free
            .min(self.budget.checked_sub(self.used)?)
            .min(self.backend_free)
            .checked_sub(self.pending)?
            .checked_sub(self.reserve)
    }
}

// Caller orders measured, independently validated profiles. CPU is an explicit final option.
// Neither a device name nor shared system memory is an input.
pub fn select(
    host: Host,
    devices: &[Device],
    profiles: &[Profile],
    min_ctx: u32,
) -> Option<(Backend, Option<u32>, u16)> {
    if !matches!(min_ctx, 16384 | 32768) {
        return None;
    }
    for p in profiles {
        if !p.qualified
            || p.physical_ctx < min_ctx
            || p.host_mib == 0
            || p.commit_mib == 0
            || !host.admits(p.host_mib, p.commit_mib)
        {
            continue;
        }
        let Some(kv) = kv_mib(p.slots, p.physical_ctx) else {
            continue;
        };
        if p.host_mib.checked_add(p.gpu_mib).is_none_or(|sum| sum < kv) {
            continue;
        }
        if p.backend == Backend::Cpu {
            if p.layers == 0 && p.gpu_mib == 0 && p.host_mib >= kv {
                return Some((Backend::Cpu, None, 0));
            }
        } else if p.layers > 0 && p.layers <= 33 && p.gpu_mib > 0 {
            if let Some((_, node)) = devices
                .iter()
                .filter_map(|d| Some((d.headroom(p.backend)?.checked_sub(p.gpu_mib)?, d.node)))
                .max()
            {
                return Some((p.backend, Some(node), p.layers));
            }
        }
    }
    None
}

#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Failure {
    Spawn,
    Health,
    Owner,
    Pressure,
    Cancel,
    Interrupted,
    OutOfMemory,
}
pub fn may_fallback(
    failure: Failure,
    exposed: bool,
    reaped: bool,
    cpu_revalidated: bool,
    attempt: u8,
) -> bool {
    !exposed
        && reaped
        && cpu_revalidated
        && attempt == 0
        && matches!(failure, Failure::Spawn | Failure::Health)
}

#[cfg(test)]
mod tests {
    use super::*;
    fn host() -> Host {
        Host {
            total: 16384,
            available: 14000,
            commit_free: 16000,
            reserve: 2048,
            held: false,
        }
    }
    fn gpu() -> Device {
        Device {
            node: 2,
            chassis: Chassis::Laptop,
            verified_discrete: true,
            identity_matches: true,
            fresh: true,
            driver_verified: true,
            vulkan_ok: true,
            cuda124_ok: true,
            cuda135_ok: true,
            sm: 86,
            driver: 59000,
            on_ac: true,
            thermal_ok: true,
            power_ok: true,
            dedicated: 8192,
            free: 6600,
            budget: 6000,
            used: 700,
            backend_free: 5900,
            pending: 300,
            reserve: 800,
        }
    }
    fn profiles() -> [Profile; 2] {
        let cpu = Profile {
            backend: Backend::Cpu,
            layers: 0,
            slots: 1,
            physical_ctx: 32768,
            host_mib: 9000,
            commit_mib: 6000,
            gpu_mib: 0,
            qualified: true,
        };
        [
            Profile {
                backend: Backend::Vulkan,
                layers: 8,
                gpu_mib: 2100,
                ..cpu
            },
            cpu,
        ]
    }
    #[test]
    fn mobile_matrix() {
        for (_sku, gb) in [
            ("3050", 4),
            ("3050", 6),
            ("3050Ti", 4),
            ("3060", 6),
            ("3070", 8),
            ("3070Ti", 8),
            ("3080", 8),
            ("3080", 16),
            ("3080Ti", 16),
        ] {
            for ram in [16, 24, 32] {
                let h = Host {
                    total: ram * 1024,
                    ..host()
                };
                let d = Device {
                    dedicated: gb * 1024,
                    free: gb * 1024 - 400,
                    budget: gb * 1024 - 100,
                    used: 300,
                    backend_free: gb * 1024 - 400,
                    ..gpu()
                };
                let uma = Device {
                    node: 0,
                    verified_discrete: false,
                    ..d
                };
                assert_eq!(
                    select(h, &[uma, d], &profiles(), 32768),
                    Some((Backend::Vulkan, Some(2), 8))
                );
                assert_eq!(
                    select(h, &[uma], &profiles(), 32768).unwrap().0,
                    Backend::Cpu
                );
            }
        }
    }
    #[test]
    fn pressure() {
        let g = gpu();
        assert_eq!(g.headroom(Backend::Vulkan), Some(4200));
        for d in [
            Device { fresh: false, ..g },
            Device {
                power_ok: false,
                ..g
            },
            Device {
                thermal_ok: false,
                ..g
            },
            Device {
                driver_verified: false,
                ..g
            },
            Device { free: 9000, ..g },
            Device { used: 7000, ..g },
            Device { on_ac: false, ..g },
            Device {
                identity_matches: false,
                ..g
            },
            Device {
                pending: u64::MAX,
                ..g
            },
            Device { free: 3199, ..g },
        ] {
            assert_eq!(
                select(host(), &[d], &profiles(), 32768).unwrap().0,
                Backend::Cpu
            )
        }
        for h in [
            Host {
                held: true,
                ..host()
            },
            Host {
                available: 11047,
                ..host()
            },
            Host {
                commit_free: 8047,
                ..host()
            },
        ] {
            assert_eq!(select(h, &[g], &profiles(), 32768), None);
        }
    }
    #[test]
    fn legacy_and_full() {
        for sm in [61, 75, 86] {
            let g = Device { sm, ..gpu() };
            assert!(g.headroom(Backend::Cuda124).is_some());
            assert_eq!(g.headroom(Backend::Cuda135).is_some(), sm >= 75);
            assert!(Device { driver: 55177, ..g }
                .headroom(Backend::Cuda124)
                .is_none());
        }
        for layers in [4, 16, 24, 33] {
            let p = Profile {
                layers,
                gpu_mib: 4200,
                ..profiles()[0]
            };
            assert!(select(host(), &[gpu()], &[p], 32768).is_some());
            assert!(select(host(), &[gpu()], &[Profile { gpu_mib: 4201, ..p }], 32768).is_none());
        }
    }
    #[test]
    fn contexts_and_oom() {
        assert_eq!(kv_mib(2, 32768), Some(2048));
        assert_eq!(kv_mib(1, 16384), Some(512));
        let p = Profile {
            physical_ctx: 16384,
            ..profiles()[1]
        };
        assert!(select(host(), &[], &[p], 32768).is_none());
        for f in [
            Failure::Spawn,
            Failure::Health,
            Failure::Owner,
            Failure::Pressure,
            Failure::Cancel,
            Failure::Interrupted,
            Failure::OutOfMemory,
        ] {
            assert!(!may_fallback(f, true, true, true, 0));
            assert!(!may_fallback(f, false, false, true, 0));
            assert!(!may_fallback(f, false, true, true, 1));
            assert_eq!(
                may_fallback(f, false, true, true, 0),
                matches!(f, Failure::Spawn | Failure::Health)
            );
        }
    }
}
