//! Synthetic transport controls. No business interpreter or adoption path.
use ft25_interop::{sha, Budget, Grant, Live, Phase, CONTROLLER};
use ft25_runtime::authority::{Binding, Purpose, NS, RUNTIME};
use ft_lab::{
    attestation::{weight, EXECUTABLE},
    scheduler::{Scope, E},
};

pub fn grant(kind: &str, packet: &[u8], request: &[u8]) -> Grant {
    Grant {
        binding: Binding {
            scope: Scope {
                session: 1,
                case: 1,
                revision: 1,
                edition: 1,
                epoch: 1,
                grant: 1,
                canvas: 0,
            },
            purpose: Purpose::Knowledge,
            source: sha(b"runtime registration"),
            permission: sha(b"read only"),
            runtime: RUNTIME.to_owned(),
        },
        header: ft25_interop::canonical_digest(request).unwrap(),
        negotiation_sha256: std::array::from_fn(|_| sha(request)),
        authority_version: "1.1".into(),
        kind: kind.into(),
        issued: 100,
        until: 200,
        policy_sha256: sha(b"synthetic test approval"),
        original_sha256: sha(packet),
        request_sha256: sha(request),
        worker_sha256: sha(b"synthetic worker"),
        model: weight(E).unwrap().to_owned(),
        server: EXECUTABLE.into(),
        executable: CONTROLLER.into(),
        role: "knowledge".into(),
        worker_role: E.into(),
        phase: Phase::Lookup,
    }
}

pub fn live<'a>(grant: &'a Grant, original: &'a [u8], request: &'a [u8]) -> Live<'a> {
    Live {
        grant,
        original,
        request,
        epoch_s: 100,
        monotonic_ns: NS,
    }
}

pub fn budget() -> Budget {
    Budget {
        begin: NS,
        end: 1801 * NS,
        limit: 241 * NS,
    }
}
