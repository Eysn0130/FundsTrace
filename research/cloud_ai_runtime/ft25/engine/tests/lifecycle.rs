use ft25_runtime::{
    authority::{Authority, Binding, Budget, Purpose, NS, RUNTIME},
    positions::{Plan, Resources, Role, Worker},
    review::{Request, Session, Tool, Turn},
    Checked,
};
use ft_lab::scheduler::{digest, Scope, Q};
use serde_json::{json, Value};

const T: u64 = 7200 * NS;
const END: u64 = T + 1800 * NS;

fn owner() -> Binding {
    Binding {
        scope: Scope {
            session: 1,
            epoch: 1,
            case: 41,
            revision: 1,
            edition: 2,
            canvas: 20,
            grant: 5,
        },
        purpose: Purpose::Pair,
        source: digest("original source bytes"),
        permission: digest("read-only"),
        runtime: RUNTIME.to_owned(),
    }
}

fn worker(role: Role) -> Worker {
    let n = match role {
        Role::First => 20,
        Role::Other => 23,
        Role::Review => 45,
    };
    Worker {
        role,
        pid: n,
        port: 2000 + n as u16,
        birth: 76 + u64::from(n),
    }
}

fn first() -> String {
    json!({"state":"unabridged fixture","questions":{"choice":{"type":"choice","instructions":"choose",
        "criteria":{"A":"one","B":"two","DEFER":"insufficient"}}}}).to_string()
}

fn question() -> Value {
    json!({"role":"user","content":"registered input"})
}

fn turn(messages: Vec<Value>, tools: bool, prefix: bool) -> String {
    let mut v = json!({"model":Q,"temperature":0,"stream":true,"seed":20261122,
        "cache_prompt":prefix,"messages":messages,"chat_template_kwargs":{"enable_thinking":false}});
    if tools {
        v["parallel_tool_calls"] = json!(false);
        v["tools"] = json!([{"function":{"name":"mcp__fundstrace__read"}}]);
    } else {
        v["json_schema"] = json!({"type":"object"});
    }
    v.to_string()
}

fn ticket() -> Tool {
    Tool {
        name: "read".into(),
        call_id_sha256: digest("k"),
        result_sha256: digest("page"),
        accepted: false,
    }
}

fn continued() -> Vec<Value> {
    vec![
        question(),
        json!({"role":"assistant","tool_calls":[{"id":"k",
        "function":{"name":"mcp__fundstrace__read","arguments":"{}"}}]}),
        json!({"role":"tool","tool_call_id":"k","content":"page"}),
    ]
}

fn session() -> Session {
    Session::open(owner(), digest(&first()), T, END).unwrap()
}

fn push(s: &mut Session, w: Worker, turn: Turn, body: &str) -> Checked<()> {
    let b = owner();
    let limit = match turn {
        Turn::First => T + 180 * NS,
        Turn::Blind => T + 360 * NS,
        _ => END,
    };
    let r = Request {
        binding: &b,
        worker: w,
        turn,
        body,
        limit,
    };
    let sent = s.send(r, T + 2 * NS)?;
    assert_eq!(sent, digest(body));
    s.finish(&b, &sent, w, T + 3 * NS)
}

fn judges() -> Session {
    let mut s = session();
    for role in [Role::First, Role::Other] {
        push(&mut s, worker(role), Turn::First, &first()).unwrap();
    }
    s
}

fn investigation() -> Session {
    let mut s = judges();
    let q = worker(Role::Review);
    push(
        &mut s,
        q,
        Turn::Blind,
        &turn(vec![question()], false, false),
    )
    .unwrap();
    push(
        &mut s,
        q,
        Turn::Evidence,
        &turn(vec![question()], true, false),
    )
    .unwrap();
    s
}

#[test]
fn fixed_deadline_survives_stage_changes() {
    let mut t = Budget::from_provider(T, END).unwrap();
    assert!(t.first(T, T + 180 * NS).is_ok());
    assert!(t.first(T, T + 180 * NS + 1).is_err());
    assert!(t.blind(T + 5 * NS, T + 365 * NS).is_ok());
    assert!(t.blind(T + 6 * NS, T + 366 * NS).is_err());
    assert!(t.general(END - 1, END).is_ok());
    assert!(t.general(END, END).is_err());
    assert!(t.general(END - 1, END + 1).is_err());
    assert!(Budget::from_provider(T, END + 1).is_err());
    assert!(Budget::from_provider(T + 181 * NS, END).is_err());
}

#[test]
fn prior_session_cannot_resume_after_a_b_a() {
    let mut a = Authority::default();
    let old = owner();
    a.bind(old.clone()).unwrap();
    let mut mid = old.clone();
    mid.scope.epoch += 1;
    mid.scope.case += 1;
    a.bind(mid.clone()).unwrap();
    assert!(a.active(&old).is_err());
    a.revoke(&mid).unwrap();
    assert!(a.bind(old.clone()).is_err());
    let mut latest = old.clone();
    latest.scope.epoch += 2;
    a.bind(latest.clone()).unwrap();
    assert_ne!(latest.id(), old.id());
    assert!(a.active(&mid).is_err());
    assert!(a.revoke(&old).is_err());
    assert!(a.active(&latest).is_ok());
}

#[test]
fn holdings_constrain_placement() {
    let mut r = Resources {
        total: 16384,
        used: 750,
        cpus: vec![0, 1, 2, 3, 4],
        quota: 400000,
        period: 100000,
    };
    let normal = r.layout(Plan::Reference, Role::Review).unwrap();
    assert_eq!(normal.mask, r.cpus);
    assert_eq!(r.layout(Plan::Pinned, Role::First).unwrap().mask, r.cpus);
    assert_eq!(
        r.layout(Plan::Pinned, Role::Review).unwrap().mask,
        vec![0, 1, 2, 3]
    );
    r.used = 3000;
    assert!(r.layout(Plan::Pinned, Role::Review).is_err());
    r.total = 24576;
    assert!(r.layout(Plan::Pinned, Role::Review).is_ok());
    r.quota = 399999;
    assert!(r.layout(Plan::Reference, Role::Review).is_err());
    r.quota = 400000;
    r.cpus[2] = 1;
    assert!(r.layout(Plan::Pinned, Role::Review).is_err());
}

#[test]
fn independent_first_leases_only() {
    let mut s = session();
    let w = worker(Role::First);
    push(&mut s, w, Turn::First, &first()).unwrap();
    let mut other = worker(Role::Other);
    other.pid = w.pid;
    assert!(push(&mut s, other, Turn::First, &first()).is_err());
    assert!(push(&mut s, worker(Role::Other), Turn::First, &first()).is_err());
    assert!(push(&mut session(), worker(Role::Other), Turn::First, &first()).is_err());
    assert!(push(&mut session(), w, Turn::First, &(first() + " ")).is_err());
}

#[test]
fn blind_required_with_no_grants_or_prefix() {
    let q = worker(Role::Review);
    for (k, tools, prefix) in [
        (Turn::Blind, true, false),
        (Turn::Blind, false, true),
        (Turn::Evidence, true, false),
    ] {
        assert!(push(&mut judges(), q, k, &turn(vec![question()], tools, prefix)).is_err());
    }
}

#[test]
fn exact_return_then_reuse_only_inside_current_scope() {
    for (next, tools, prefix) in [(Turn::Evidence, true, true), (Turn::Final, false, false)] {
        let mut s = investigation();
        s.tool(&owner(), ticket(), T + 4 * NS).unwrap();
        push(
            &mut s,
            worker(Role::Review),
            next,
            &turn(continued(), tools, prefix),
        )
        .unwrap();
        assert_eq!(s.counts(), (5, 1));
    }
}

#[test]
fn stale_or_foreign_result_never_advances() {
    for i in 0..7 {
        let mut s = investigation();
        let mut m = continued();
        let mut w = worker(Role::Review);
        if i != 0 {
            s.tool(&owner(), ticket(), T + 5 * NS).unwrap();
        }
        match i {
            1 => m[2]["content"] = json!("changed"),
            2 => m[0]["content"] = json!("changed"),
            3 => m[1]["tool_calls"][0]["id"] = json!("different"),
            4 => m[1]["tool_calls"].as_array_mut().unwrap().push(json!({})),
            5 => w.birth += 1,
            _ => (),
        }
        let (kind, tools) = if i == 6 {
            (Turn::Final, false)
        } else {
            (Turn::Evidence, true)
        };
        assert!(push(&mut s, w, kind, &turn(m, tools, true)).is_err());
    }
}

#[test]
fn duplicate_grant_and_other_tools_are_not_authorized() {
    let mut s = investigation();
    s.tool(&owner(), ticket(), T + 6 * NS).unwrap();
    assert!(s.tool(&owner(), ticket(), T + 6 * NS).is_err());
    let mut bad = ticket();
    bad.name = "write".into();
    assert!(investigation().tool(&owner(), bad, T + 7 * NS).is_err());
}

#[test]
fn interruption_or_late_response_closes_session() {
    for i in 0..4 {
        let mut s = session();
        let mut b = owner();
        let w = worker(Role::First);
        let body = first();
        let req = Request {
            binding: &b,
            turn: Turn::First,
            worker: w,
            body: &body,
            limit: T + 180 * NS,
        };
        let id = s.send(req, T + 1).unwrap();
        match i {
            0 => s.cancel(),
            1 => b.scope.grant += 1,
            2 => b.source = digest("new"),
            _ => (),
        };
        let when = if i == 3 { T + 180 * NS } else { T + 2 };
        assert!(s.finish(&b, &id, w, when).is_err());
        assert!(push(&mut s, w, Turn::First, &first()).is_err());
    }
}
