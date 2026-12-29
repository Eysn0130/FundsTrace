//! Offline Windows-policy vectors only. No hardware or model access.
use crate::placement::{select, Backend, Chassis, Device, Host, Profile};
use serde::Deserialize;
use serde_json::{json, Value};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Identity {
    pub vendor: u16,
    pub device: u16,
    pub luid: u64,
    pub node_mask: u32,
}

#[derive(Clone, Copy, Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Sample {
    pub ordinal: u32,
    pub dxgi: Identity,
    pub runtime: Identity,
    pub dedicated_mib: u64,
    pub driver_free_mib: u64,
    pub local_budget_mib: u64,
    pub local_used_mib: u64,
    pub backend_free_mib: u64,
    pub pending_mib: u64,
    pub discrete: bool,
    pub on_ac: bool,
    pub age_ms: u64,
    pub throttle: bool,
    pub watts: u16,
    pub tgp: u16,
    pub temp_c: u8,
    pub limit_c: u8,
    pub driver: u32,
    pub driver_ok: bool,
    pub sm: u16,
    pub cuda_binary_compatible: bool,
    #[serde(default)]
    pub cuda124_image: bool,
    #[serde(default)]
    pub cuda135_image: bool,
    pub vulkan_supported: bool,
}

impl Sample {
    pub fn as_device(self, chassis: Chassis) -> Device {
        let id = self.dxgi;
        Device {
            chassis,
            node: self.ordinal,
            verified_discrete: self.discrete,
            identity_matches: id == self.runtime
                && id.vendor == 0x10de
                && id.device > 0
                && id.luid > 0
                && id.node_mask.is_power_of_two(),
            fresh: self.age_ms <= 1000,
            driver_verified: self.driver_ok && self.driver > 0,
            vulkan_ok: self.vulkan_supported,
            cuda124_ok: self.cuda_binary_compatible && self.cuda124_image,
            cuda135_ok: self.cuda_binary_compatible && self.cuda135_image,
            sm: self.sm,
            driver: self.driver,
            on_ac: self.on_ac,
            thermal_ok: self.temp_c > 0 && self.temp_c < self.limit_c && !self.throttle,
            power_ok: self.tgp > 0 && self.watts < self.tgp,
            dedicated: self.dedicated_mib,
            free: self.driver_free_mib,
            budget: self.local_budget_mib,
            used: self.local_used_mib,
            backend_free: self.backend_free_mib,
            pending: self.pending_mib,
            reserve: 768,
        }
    }
    // Numerical component of the shipped 24-layer Vulkan filter only.
    pub fn baseline_memory_test(self) -> bool {
        self.dedicated_mib >= 7500 && (6400..=self.dedicated_mib).contains(&self.driver_free_mib)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Vector {
    pub simulation_only: bool,
    pub chassis: String,
    pub ram_mib: u64,
    pub available_mib: u64,
    pub commit_free_mib: u64,
    pub import_hold: bool,
    pub slots: u16,
    pub logical_context: u32,
    pub devices: Vec<Sample>,
}

pub fn simulate(x: &Vector) -> Result<Value, &'static str> {
    if !x.simulation_only
        || x.devices.len() > 16
        || !(1..=2).contains(&x.slots)
        || !matches!(x.logical_context, 16384 | 32768)
    {
        return Err("invalid simulation");
    }
    let chassis = match x.chassis.as_str() {
        "laptop" => Chassis::Laptop,
        "desktop" => Chassis::Desktop,
        "unknown" => Chassis::Unknown,
        _ => return Err("unrecognized chassis"),
    };
    let h = Host {
        total: x.ram_mib,
        available: x.available_mib,
        commit_free: x.commit_free_mib,
        reserve: 2048,
        held: x.import_hold,
    };
    let mut devices = Vec::new();
    for (i, s) in x.devices.iter().enumerate() {
        if x.devices[..i].iter().any(|d| {
            d.ordinal == s.ordinal
                || (d.dxgi.luid == s.dxgi.luid && d.dxgi.node_mask == s.dxgi.node_mask)
        }) {
            return Err("ambiguous adapter");
        }
        devices.push(s.as_device(chassis));
    }
    let mut alternatives = Vec::new();
    for backend in [
        Backend::Cpu,
        Backend::Vulkan,
        Backend::Cuda124,
        Backend::Cuda135,
    ] {
        // Intentionally illustrative memory envelopes. "qualified" here is
        // a simulation input and cannot create an executable GPU profile.
        for (layers, budget) in [
            (0, 0),
            (4, 1600),
            (8, 2400),
            (16, 3600),
            (24, 5200),
            (33, 8050),
        ] {
            if (layers == 0) != (backend == Backend::Cpu) {
                continue;
            }
            let additional = u64::from(x.slots - 1) * 1536;
            let profile = Profile {
                backend,
                layers,
                slots: x.slots,
                physical_ctx: 32768,
                host_mib: 11520 + additional,
                commit_mib: 8192 + additional,
                gpu_mib: if layers == 0 { 0 } else { budget + additional },
                qualified: true,
            };
            let selected = select(h, &devices, &[profile], x.logical_context);
            alternatives.push(json!({"backend":format!("{backend:?}"),"layers":layers,
                "assumed_gpu_mib":profile.gpu_mib,"fits_simulation":selected.is_some(),
                "ordinal":selected.and_then(|v|v.1)}));
        }
    }
    Ok(
        json!({"simulation_only":true,"hardware_qualified":false,"physical_ctx":32768,
        "numeric_baseline":x.devices.iter().map(|s|s.baseline_memory_test()).collect::<Vec<_>>(),
        "alternatives":alternatives}),
    )
}

#[cfg(test)]
mod tests {
    use super::*;
    fn sample() -> Sample {
        let id = Identity {
            vendor: 0x10de,
            device: 1,
            luid: 151,
            node_mask: 1,
        };
        Sample {
            ordinal: 1,
            dxgi: id,
            runtime: id,
            dedicated_mib: 4096,
            driver_free_mib: 3600,
            local_budget_mib: 3712,
            local_used_mib: 256,
            backend_free_mib: 3400,
            pending_mib: 16,
            discrete: true,
            on_ac: true,
            age_ms: 100,
            throttle: false,
            watts: 36,
            tgp: 75,
            temp_c: 73,
            limit_c: 82,
            driver: 59000,
            driver_ok: true,
            sm: 86,
            cuda_binary_compatible: true,
            cuda124_image: true,
            cuda135_image: true,
            vulkan_supported: true,
        }
    }
    fn vector() -> Vector {
        Vector {
            simulation_only: true,
            chassis: "laptop".into(),
            ram_mib: 16384,
            available_mib: 14400,
            commit_free_mib: 12288,
            import_hold: false,
            slots: 1,
            logical_context: 32768,
            devices: vec![sample()],
        }
    }
    fn fits(x: &Vector, b: &str, n: u64) -> bool {
        simulate(x).unwrap()["alternatives"]
            .as_array()
            .unwrap()
            .iter()
            .any(|v| v["backend"] == b && v["layers"] == n && v["fits_simulation"] == true)
    }
    #[test]
    fn no_name_or_shared_ram() {
        let mut x = vector();
        let g = sample();
        assert!(!g.baseline_memory_test());
        assert!(fits(&x, "Cpu", 0) && fits(&x, "Vulkan", 8) && !fits(&x, "Vulkan", 24));
        assert!(fits(&x, "Cuda124", 4) && fits(&x, "Cuda135", 4));
        for s in [
            Sample {
                runtime: Identity {
                    luid: 2,
                    ..g.runtime
                },
                ..g
            },
            Sample {
                runtime: Identity {
                    node_mask: 2,
                    ..g.runtime
                },
                ..g
            },
            Sample {
                runtime: Identity {
                    device: 5,
                    ..g.runtime
                },
                ..g
            },
            Sample {
                discrete: false,
                ..g
            },
            Sample { on_ac: false, ..g },
            Sample { age_ms: 1001, ..g },
            Sample { watts: g.tgp, ..g },
            Sample {
                temp_c: g.limit_c,
                ..g
            },
            Sample {
                throttle: true,
                ..g
            },
            Sample {
                local_budget_mib: 0,
                ..g
            },
            Sample {
                driver_ok: false,
                ..g
            },
            Sample {
                pending_mib: 3072,
                ..g
            },
        ] {
            x.devices = vec![s];
            assert!(fits(&x, "Cpu", 0) && !fits(&x, "Vulkan", 4) && !fits(&x, "Cuda124", 4));
        }
    }
    #[test]
    fn refuse_ambiguous_or_unbounded_profiles() {
        let mut x = vector();
        x.slots = 2;
        assert!(!fits(&x, "Cpu", 0));
        x.slots = 1;
        x.logical_context = 16384;
        assert_eq!(simulate(&x).unwrap()["physical_ctx"], 32768);
        x.import_hold = true;
        assert!(!fits(&x, "Cpu", 0));
        x.devices.push(sample());
        assert!(simulate(&x).is_err());
        x.devices.clear();
        x.simulation_only = false;
        assert!(simulate(&x).is_err());
    }
    #[test]
    fn large_secondary_card_and_old_cuda() {
        let mut x = vector();
        let g = sample();
        let big = Sample {
            dxgi: Identity {
                luid: 471,
                ..g.dxgi
            },
            runtime: Identity {
                luid: 471,
                ..g.runtime
            },
            ordinal: 3,
            dedicated_mib: 16384,
            driver_free_mib: 12000,
            backend_free_mib: 11000,
            local_budget_mib: 12000,
            sm: 61,
            ..g
        };
        x.devices = vec![
            Sample {
                discrete: false,
                ..g
            },
            big,
        ];
        assert!(big.baseline_memory_test());
        assert!(fits(&x, "Cuda124", 33) && !fits(&x, "Cuda135", 4));
        x.chassis = "unknown".into();
        assert!(!fits(&x, "Cuda124", 4));
        x.chassis = "desktop".into();
        assert!(fits(&x, "Vulkan", 33));
    }
}
