//! Bind an M17 admission to its originally selected adapter. Recheck
//! against post-allocation budgets without charging the same bytes twice.
use crate::{ensure, Backend, Checked, Lane, Plan, Snapshot};
use ft_lab::{
    laptop::{simulate, Identity, Sample, Vector},
    placement::{kv_mib, Chassis, Host},
    scheduler::Scope,
};
use serde::{Deserialize, Serialize};

const MIB: u64 = 1 << 20;

#[derive(Clone, Copy, Debug, Default, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Bytes {
    pub resident: u64,
    pub committed: u64,
    pub local: u64,
}

struct RemainingMib {
    resident: u64,
    committed: u64,
    local: u64,
}

impl Bytes {
    fn remaining(self, charged: Self) -> Checked<RemainingMib> {
        // Divide only after subtraction. A one-byte excess is over budget.
        fn difference(limit: u64, used: u64) -> Checked<u64> {
            Ok(limit
                .checked_sub(used)
                .ok_or("allocation_exceeded")?
                .div_ceil(MIB))
        }
        Ok(RemainingMib {
            resident: difference(self.resident, charged.resident)?,
            committed: difference(self.committed, charged.committed)?,
            local: difference(self.local, charged.local)?,
        })
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
struct Adapter {
    node: u32,
    identity: Identity,
    driver: u32,
    dedicated: u64,
    capability: u16,
    power_limit: u16,
    heat_limit: u8,
}

impl From<Sample> for Adapter {
    fn from(s: Sample) -> Self {
        Self {
            node: s.ordinal,
            identity: s.dxgi,
            driver: s.driver,
            dedicated: s.dedicated_mib,
            capability: s.sm,
            power_limit: s.tgp,
            heat_limit: s.limit_c,
        }
    }
}

pub struct Reserved {
    pub plan: Plan,
    pub ordinal: Option<u32>,
    pub slots: u16,
    pub ceiling: Bytes,
    owner: Scope,
    ram: u64,
    lane: Lane,
    chassis: Chassis,
    adapter: Option<Adapter>,
}

fn inventory(v: &Vector) -> Checked<Chassis> {
    ensure(
        v.simulation_only && (1..=2).contains(&v.slots) && v.devices.len() <= 16,
        "inventory",
    )?;
    for (i, d) in v.devices.iter().enumerate() {
        ensure(
            v.devices[..i].iter().all(|x| {
                x.ordinal != d.ordinal
                    && (x.dxgi.luid != d.dxgi.luid || x.dxgi.node_mask != d.dxgi.node_mask)
            }),
            "ambiguous",
        )?;
    }
    match v.chassis.as_str() {
        "laptop" => Ok(Chassis::Laptop),
        "desktop" => Ok(Chassis::Desktop),
        "unknown" => Ok(Chassis::Unknown),
        _ => Err("chassis"),
    }
}

fn adapter(v: &Vector, ordinal: u32) -> Checked<Sample> {
    v.devices
        .iter()
        .find(|s| s.ordinal == ordinal)
        .copied()
        .ok_or("device_missing")
}

fn charged(total: u64, free: u64, bytes: u64) -> bool {
    total
        .checked_sub(free)
        .is_some_and(|n| bytes.div_ceil(MIB) <= n)
}

impl Reserved {
    pub fn admit(offer: &Snapshot, plan: Plan, lane: Lane) -> Checked<Self> {
        let v = &offer.view;
        let chassis = inventory(v)?;
        let owner = &offer.owner;
        ensure(
            [
                owner.case,
                owner.session,
                owner.grant,
                owner.edition,
                owner.epoch,
                owner.revision,
            ]
            .iter()
            .all(|&x| x > 0),
            "scope",
        )?;
        ensure(v.logical_context == lane.window(), "logical_context")?;
        let original = simulate(v)?;
        let rows = original["alternatives"]
            .as_array()
            .ok_or("missing_profiles")?;
        let found = rows
            .iter()
            .find(|r| {
                r["backend"] == plan.backend.name()
                    && r["layers"] == plan.layers
                    && r["fits_simulation"] == true
            })
            .ok_or("unavailable")?;
        let ordinal = found["ordinal"]
            .as_u64()
            .map(|n| u32::try_from(n).map_err(|_| "ordinal"))
            .transpose()?;
        ensure(ordinal.is_none() == (plan.backend == Backend::Cpu), "role")?;
        let adapter = ordinal
            .map(|n| adapter(v, n).map(Adapter::from))
            .transpose()?;
        // M17 illustrative ceilings only. A shared server always pays for the physical window.
        let more = u64::from(v.slots - 1) * 1536;
        let ceiling = Bytes {
            resident: (11520 + more) * MIB,
            committed: (8192 + more) * MIB,
            local: found["assumed_gpu_mib"].as_u64().ok_or("profile")? * MIB,
        };
        let out = Self {
            plan,
            ordinal,
            slots: v.slots,
            owner: owner.clone(),
            ram: v.ram_mib,
            adapter,
            ceiling,
            lane,
            chassis,
        };
        out.sample(offer, Bytes::default())?;
        Ok(out)
    }

    pub fn kv_floor(&self) -> u64 {
        // Admission rejects anything but 1 or 2 slots of this size.
        kv_mib(self.slots, 32768).expect("admitted physical window")
    }

    pub fn same_owner(&self, s: &Scope) -> bool {
        self.owner == *s
    }

    pub fn matches(&self, offer: &Snapshot) -> Checked<()> {
        let v = &offer.view;
        ensure(self.same_owner(&offer.owner), "binding_changed")?;
        ensure(
            inventory(v)? == self.chassis
                && self.ram == v.ram_mib
                && self.slots == v.slots
                && v.logical_context == self.lane.window(),
            "profile_changed",
        )
    }

    pub fn sample(&self, offer: &Snapshot, usage: Bytes) -> Checked<()> {
        self.matches(offer)?;
        let v = &offer.view;
        let left = self.ceiling.remaining(usage)?;
        let host = Host {
            total: v.ram_mib,
            available: v.available_mib,
            commit_free: v.commit_free_mib,
            reserve: 2048,
            held: v.import_hold,
        };
        ensure(
            charged(host.total, host.available, usage.resident),
            "unaccounted_ram",
        )?;
        ensure(host.admits(left.resident, left.committed), "host_pressure")?;
        if let Some(bound) = self.adapter {
            let s = adapter(v, bound.node)?;
            ensure(Adapter::from(s) == bound, "binding_changed")?;
            let d = s.as_device(self.chassis);
            ensure(
                usage.local.div_ceil(MIB) <= d.used
                    && charged(d.dedicated, d.free, usage.local)
                    && charged(d.dedicated, d.backend_free, usage.local),
                "unaccounted_device",
            )?;
            ensure(
                d.headroom(self.plan.backend.native())
                    .is_some_and(|n| n >= left.local),
                "device_pressure",
            )?;
        }
        Ok(())
    }
}
