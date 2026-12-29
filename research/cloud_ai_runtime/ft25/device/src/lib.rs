//! Stateful simulation for the portable offline Windows inventory probe.
//! No hardware API, child executable, model dispatch or application permission.
pub mod controls;
pub mod protocol;
mod reservation;
use ft_lab::placement::{self, may_fallback, Failure};
use ft_lab::{laptop::Vector, scheduler::Scope};
pub use reservation::Bytes;
use reservation::Reserved;
use serde::{Deserialize, Serialize};

pub type Checked<T> = Result<T, &'static str>;

fn ensure(ok: bool, reason: &'static str) -> Checked<()> {
    if ok {
        Ok(())
    } else {
        Err(reason)
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Backend {
    Cpu,
    Vulkan,
    Cuda124,
    Cuda135,
}

impl Backend {
    fn native(self) -> placement::Backend {
        match self {
            Self::Cpu => placement::Backend::Cpu,
            Self::Vulkan => placement::Backend::Vulkan,
            Self::Cuda124 => placement::Backend::Cuda124,
            Self::Cuda135 => placement::Backend::Cuda135,
        }
    }
    fn name(self) -> &'static str {
        match self {
            Self::Cpu => "Cpu",
            Self::Vulkan => "Vulkan",
            Self::Cuda124 => "Cuda124",
            Self::Cuda135 => "Cuda135",
        }
    }
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, Eq, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Plan {
    pub backend: Backend,
    pub layers: u16,
}

const CPU: Plan = Plan {
    backend: Backend::Cpu,
    layers: 0,
};

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Lane {
    Chat,
    Review,
}

impl Lane {
    fn window(self) -> u32 {
        match self {
            Self::Chat => 32768,
            Self::Review => 16384,
        }
    }
    fn limit_ms(self) -> u64 {
        match self {
            Self::Chat => 240000,
            Self::Review => 360000,
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Snapshot {
    pub at_ms: u64,
    pub owner: Scope,
    pub view: Vector,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Claim {
    pub measured: Snapshot,
    pub actual: Plan,
    // An empty list identifies CPU. A GPU requires exactly one ordinal.
    pub devices: Vec<u32>,
    pub physical_context_per_slot: u32,
    pub charged: Bytes,
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Fault {
    Spawn,
    Health,
    Owner,
    Pressure,
    Cancel,
    Interrupted,
    OutOfMemory,
}

impl Fault {
    fn kind(self) -> Failure {
        match self {
            Self::Spawn => Failure::Spawn,
            Self::Health => Failure::Health,
            Self::Owner => Failure::Owner,
            Self::Pressure => Failure::Pressure,
            Self::Cancel => Failure::Cancel,
            Self::Interrupted => Failure::Interrupted,
            Self::OutOfMemory => Failure::OutOfMemory,
        }
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq, Serialize)]
#[serde(rename_all = "snake_case")]
enum State {
    Starting,
    Running,
    AwaitingCleanup,
    Stopping,
    Reaped,
    Blocked,
    Complete,
}

#[derive(Clone, Copy, Debug, Serialize)]
pub struct Receipt {
    pub simulation_only: bool,
    pub hardware_qualified: bool,
    pub dispatch_allowed: bool,
    pub plan: Plan,
    pub logical_context: u32,
    pub physical_context_per_slot: u32,
    pub slots: u16,
    pub kv_floor_mib: u64,
    pub caps_bytes: Bytes,
    pub attempts: u8,
    pub exposed: bool,
    pub stale_callbacks: u32,
    pub first_fault: Option<Fault>,
    pub first_denial: Option<&'static str>,
    pub latest_denial: Option<&'static str>,
    pub remaining_ms: u64,
    pub simulation_complete: bool,
    pub cleanup_observed: bool,
    state: State,
}

pub struct Lease {
    reservation: Reserved,
    current: Receipt,
    lane: Lane,
    now: u64,
    until: u64,
    retry: bool,
}

#[derive(Clone, Copy, Debug, Deserialize, Eq, PartialEq)]
#[serde(rename_all = "snake_case")]
pub enum Stage {
    FirstInput,
    InFlight,
    Reply,
}

impl Lease {
    pub fn open(initial: &Snapshot, plan: Plan, lane: Lane, until: u64) -> Checked<Self> {
        let now = initial.at_ms;
        ensure(now < until && until - now <= lane.limit_ms(), "deadline")?;
        let reservation = Reserved::admit(initial, plan, lane)?;
        let current = Receipt {
            simulation_only: true,
            hardware_qualified: false,
            dispatch_allowed: false,
            plan,
            logical_context: lane.window(),
            physical_context_per_slot: 32768,
            slots: reservation.slots,
            kv_floor_mib: reservation.kv_floor(),
            caps_bytes: reservation.ceiling,
            attempts: 1,
            exposed: false,
            stale_callbacks: 0,
            first_fault: None,
            first_denial: None,
            latest_denial: None,
            remaining_ms: until - now,
            simulation_complete: false,
            cleanup_observed: false,
            state: State::Starting,
        };
        Ok(Self {
            reservation,
            current,
            lane,
            now,
            until,
            retry: false,
        })
    }

    fn reject(&mut self, reason: &'static str) {
        self.current.first_denial.get_or_insert(reason);
        self.current.latest_denial = Some(reason);
        self.current.simulation_complete = false;
        self.current.state = if self.current.cleanup_observed {
            State::Blocked
        } else {
            State::Stopping
        };
        self.retry = false;
    }

    fn time(&mut self, at: u64) {
        if at < self.now {
            self.reject("clock");
            return;
        }
        self.now = at;
        self.current.remaining_ms = self.until.saturating_sub(at);
        if at >= self.until {
            self.reject("timeout");
        }
    }

    // Each scenario owns one synthetic lease. Never let a later callback
    // for its first worker settle or cancel the revalidated CPU attempt.
    fn current(&mut self, attempt: u8) -> bool {
        if attempt == self.current.attempts {
            return true;
        }
        if attempt > 0 && attempt < self.current.attempts {
            self.current.stale_callbacks += 1;
        } else {
            self.reject("generation");
        }
        false
    }

    pub fn sample(&mut self, attempt: u8, stage: Stage, claim: &Claim) {
        if !self.current(attempt) {
            return;
        }
        self.time(claim.measured.at_ms);
        let state = self.current.state;
        let expected = match stage {
            Stage::FirstInput => State::Starting,
            Stage::InFlight | Stage::Reply => State::Running,
        };
        if state != expected {
            self.reject("sequence");
            return;
        }
        if claim.actual != self.reservation.plan
            || claim.physical_context_per_slot != 32768
            || !claim.devices.iter().copied().eq(self.reservation.ordinal)
        {
            self.reject("retune");
            return;
        }
        if let Err(reason) = self.reservation.sample(&claim.measured, claim.charged) {
            self.reject(reason);
            return;
        }
        self.current.exposed = true;
        self.current.state = if stage == Stage::Reply {
            State::AwaitingCleanup
        } else {
            State::Running
        };
    }

    pub fn fault(&mut self, attempt: u8, at: u64, reason: Fault) {
        if !self.current(attempt) {
            return;
        }
        self.time(at);
        let allowed = self.current.state == State::Starting
            && self.current.plan != CPU
            && !self.current.exposed
            && self.current.attempts == 1
            && matches!(reason, Fault::Spawn | Fault::Health);
        self.current.first_fault.get_or_insert(reason);
        self.reject("worker_fault");
        self.retry = allowed;
    }

    pub fn reap(&mut self, attempt: u8, at: u64, scope: &Scope, stopped: bool, released: bool) {
        if !self.current(attempt) {
            return;
        }
        self.time(at);
        if !stopped || !released || self.current.cleanup_observed {
            self.reject("cleanup_unproven");
            self.current.state = State::Blocked;
            return;
        }
        self.current.cleanup_observed = true;
        if !self.reservation.same_owner(scope) {
            self.reject("revoked");
            return;
        }
        if self.current.state == State::AwaitingCleanup {
            self.current.simulation_complete = true;
            self.current.state = State::Complete;
        } else if self.current.state == State::Stopping {
            self.current.state = State::Reaped;
        } else {
            self.reject("unexpected_exit");
        }
    }

    pub fn retry_cpu(&mut self, fresh: &Snapshot) {
        if fresh.at_ms <= self.now {
            self.reject("stale_retry");
            return;
        }
        self.time(fresh.at_ms);
        if !self.retry || self.current.state != State::Reaped {
            self.reject("retry_denied");
            return;
        }
        let reservation = self
            .reservation
            .matches(fresh)
            .and_then(|()| Reserved::admit(fresh, CPU, self.lane));
        let valid = self.current.first_fault.is_some_and(|f| {
            may_fallback(
                f.kind(),
                self.current.exposed,
                self.current.cleanup_observed,
                reservation.is_ok(),
                self.current.attempts - 1,
            )
        });
        match reservation {
            Ok(replacement) if valid => {
                self.current.attempts += 1;
                self.current.state = State::Starting;
                self.current.cleanup_observed = false;
                self.current.plan = CPU;
                self.current.caps_bytes = replacement.ceiling;
                self.reservation = replacement;
                self.retry = false;
            }
            _ => self.reject("cpu_not_revalidated"),
        }
    }

    pub fn receipt(&self) -> Receipt {
        self.current
    }
}

#[cfg(test)]
mod tests;
