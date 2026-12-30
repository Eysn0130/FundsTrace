//! Synthetic state transitions only. The real program requires separate registration.
use ft25_ground::*;
use ft25_qcpu::{Callback, Delivery};
use ft_lab::scheduler::{digest, Scope, Q};
use serde_json::{json, Value};

const NAME: &str = "mcp__fundstrace__read_source_witness";
const NATIVE: u32 = 71;
const START: u64 = 1000;

fn who(case: u64) -> Current {
    let chat = Scope {
        case,
        session: case,
        edition: case,
        grant: 1,
        epoch: 1,
        canvas: case,
        revision: 1,
    };
    let kb = Scope {
        session: case + 100,
        ..chat.clone()
    };
    Current {
        chat,
        kb,
        edition: digest(&format!("book {case}")),
        page: digest(&format!("page {case}")),
    }
}

fn ask(n: usize) -> String {
    format!("synthetic message {n}")
}
fn key(case: u64) -> String {
    digest(&format!("lookup {case}"))
}

fn controller() -> Controller {
    let owners = [1, 2].map(|case| {
        let w = who(case);
        Owner {
            case,
            chat: w.chat.identity(),
            kb: w.kb.identity(),
            edition: w.edition,
            page: w.page,
            lookup: key(case),
        }
    });
    let turns = std::array::from_fn(|i| Step {
        case: 1 + (i % 2) as u64,
        prompt: digest(&ask(i + 1)),
        source: i < 2,
    });
    Controller::new(
        Script {
            version: VERSION.to_owned(),
            owners,
            turns,
        },
        digest("cold"),
        NATIVE,
    )
    .unwrap()
}

fn begin(n: usize, t: u64) -> Command {
    Command::Begin {
        ordinal: n,
        origin: t,
        lookup: (n <= 2).then(|| Lookup {
            request: key(n as u64),
            response: digest("response"),
            vector: digest("vector"),
            start_ns: t + 1,
            end_ns: t + 2,
        }),
    }
}

fn request(m: &[Value]) -> String {
    json!({"model":Q,"messages":m,"stream":true,"store":false,"max_tokens":256,
        "stream_options":{"include_usage":true},"temperature":0,"seed":20261122,
        "cache_prompt":false,"parallel_tool_calls":false,"chat_template_kwargs":{"enable_thinking":false},
        "tools":[{"type":"function","function":{"name":NAME,
        "description":"Read original synthetic source page R1. Return its exact source facts.",
        "parameters":{"type":"object","properties":{"page":{"type":"string","enum":["R1"]}},
        "required":["page"],"additionalProperties":false}}}]}).to_string()
}

fn call(case: u64) -> Value {
    json!({"id":format!("opaque-{case}"),"type":"function","function":{"name":NAME,"arguments":r#"{"page":"R1"}"#}})
}

fn user(n: usize) -> Value {
    json!({"role":"user","content":ask(n)})
}

fn issue(grant: &str, messages: &[Value], source: Option<&str>) -> Command {
    Command::Issue {
        grant: grant.to_owned(),
        body: request(messages),
        delivery: source.map(|v| Delivery {
            call_sha256: digest(
                &messages
                    .get(1)
                    .map(|m| m["tool_calls"][0].to_string())
                    .unwrap_or_default(),
            ),
            facts_sha256: digest(v),
        }),
    }
}

fn observed(permit: &Value, grant: &str, t: u64, tool: bool) -> Command {
    let usage = json!({"completion_tokens":13,"prompt_tokens":100,"total_tokens":113,
                    "prompt_tokens_details":{"cached_tokens":0}});
    let id = if permit["body"]
        .as_str()
        .unwrap()
        .contains("synthetic message 2")
    {
        2
    } else {
        1
    };
    let mut item = call(id);
    item["index"] = json!(0);
    let delta = if tool {
        json!({"tool_calls":[item]})
    } else {
        json!({"content":"result "})
    };
    let end = if tool { "tool_calls" } else { "stop" };
    let part =
        json!({"model":Q,"choices":[{"index":0,"delta":delta,"finish_reason":end}],"usage":usage});
    let raw = format!("data: {part}\n\ndata: [DONE]\n\n");
    let body = permit["body"].as_str().unwrap();
    let result = Callback {
        ticket: permit["ticket"].as_str().unwrap().to_owned(),
        request: digest(body),
        bytes: body.len(),
        response: digest(&raw),
        raw,
        usage,
        pid: NATIVE,
        start_ns: t,
        end_ns: t + 1,
        budget: json!({"window":32768,"reserved":256,"estimate":32,"material":58,"rendered":100,
            "prompt_sha256":digest("original")}),
    };
    Command::Observe {
        grant: grant.to_owned(),
        result: Box::new(result),
    }
}

fn opened() -> (Controller, String, Value) {
    let mut c = controller();
    let v = c.advance(&who(1), begin(1, START), START + 3).unwrap();
    let grant = v["grant"].as_str().unwrap().to_owned();
    let permit = c
        .advance(&who(1), issue(&grant, &[user(1)], None), START + 4)
        .unwrap();
    (c, grant, permit)
}

fn deliver(m: &mut Vec<Value>, case: u64) {
    m.extend([json!({"role":"assistant","content":null,"tool_calls":[call(case)]}),
              json!({"role":"tool","content":format!("page {case}"),"tool_call_id":format!("opaque-{case}")})]);
}

fn turn(c: &mut Controller, h: &mut Vec<Value>, n: usize) {
    let case = 1 + ((n - 1) % 2) as u64;
    let t = START + n as u64 * 100;
    let w = who(case);
    let v = c.advance(&w, begin(n, t), t + 3).unwrap();
    let g = v["grant"].as_str().unwrap();
    h.push(user(n));
    let mut permit = c.advance(&w, issue(g, h, None), t + 4).unwrap();
    if n <= 2 {
        let seen = c
            .advance(&w, observed(&permit, g, t + 5, true), t + 7)
            .unwrap();
        assert_eq!(seen["payload"], digest(&call(case).to_string()));
        deliver(h, case);
        permit = c
            .advance(&w, issue(g, h, Some(&format!("page {case}"))), t + 8)
            .unwrap();
    }
    c.advance(&w, observed(&permit, g, t + 9, false), t + 11)
        .unwrap();
    h.push(json!({"role":"assistant","content":"result "}));
    let cmd = Command::Return {
        grant: g.to_owned(),
        history: json!(h).to_string(),
        answer: digest("result "),
        citation: (n <= 2).then_some(w.page.clone()),
    };
    let ack = c.advance(&w, cmd, t + 12).unwrap();
    assert_eq!(ack["authority"], false);
    assert_eq!(ack["ordinal"], n);
}

#[test]
fn all_turns_and_no_restart() {
    let mut histories = [vec![], vec![]];
    let mut c = controller();
    for n in 1..=10 {
        turn(&mut c, &mut histories[(n - 1) % 2], n);
    }
    assert!(c.complete());
    assert_eq!(histories[0].len(), 12);
    assert!(c
        .advance(&who(1), begin(1, START + 2000), START + 2003)
        .is_err());
}

#[test]
fn exact_script_and_schedule() {
    assert!(Script::registered("{}").is_err());
    let mut c = controller();
    assert!(c.advance(&who(2), begin(2, START), START + 3).is_err());
    let mut c = controller();
    let bad = Command::Begin {
        ordinal: 1,
        origin: START,
        lookup: None,
    };
    assert_eq!(c.advance(&who(1), bad, START + 3), Err("retrieval"));
    let mut c = controller();
    let mut other = begin(1, START);
    if let Command::Begin {
        lookup: Some(r), ..
    } = &mut other
    {
        r.request = key(2);
    }
    assert_eq!(c.advance(&who(1), other, START + 3), Err("lookup"));
}

#[test]
fn changes_after_lookup() {
    for k in 0..12 {
        let (mut c, g, v) = opened();
        let mut w = who(1);
        match k {
            0 => w.chat.session += 1,
            1 => w.kb.session += 1,
            2 => w.chat.grant += 1,
            3 => w.chat.epoch += 1,
            4 => w.chat.case += 1,
            5 => w.kb.revision += 1,
            6 => w.chat.edition += 1,
            7 => w.kb.grant += 1,
            8 => w.page = digest("updated"),
            9 => w.edition = digest("other"),
            10 => w.chat.canvas += 1,
            _ => w.kb.epoch += 1,
        }
        assert_eq!(
            c.advance(&w, observed(&v, &g, START + 5, true), START + 7),
            Err("stale")
        );
        assert!(c
            .advance(&who(1), observed(&v, &g, START + 5, true), START + 8)
            .is_err());
    }
}

#[test]
fn stale_after_cancel_or_withdrawal() {
    for op in [Command::Cancel {}, Command::Withdraw {}] {
        let (mut c, g, v) = opened();
        assert!(c.advance(&who(1), op, START + 6).is_err());
        assert_eq!(
            c.advance(&who(1), observed(&v, &g, START + 5, true), START + 7),
            Err("retired")
        );
    }
}

#[test]
fn wrong_delivery_or_worker() {
    for k in 0..5 {
        let (mut c, g, v) = opened();
        let mut cmd = observed(&v, &g, START + 5, true);
        if let Command::Observe { result, .. } = &mut cmd {
            match k {
                0 => result.pid += 1,
                1 => result.ticket = digest("old"),
                2 => result.request = digest("changed"),
                3 => result.response = digest("changed"),
                _ => result.start_ns = START,
            }
        }
        assert_eq!(c.advance(&who(1), cmd, START + 8), Err("callback"));
    }
}

#[test]
fn no_late_or_parallel_delivery() {
    let (mut c, g, v) = opened();
    assert_eq!(
        c.advance(&who(1), observed(&v, &g, START + 5, true), START + TURN_NS),
        Err("deadline")
    );
    let (mut c, g, _) = opened();
    assert!(c
        .advance(&who(1), issue(&g, &[user(1)], None), START + 5)
        .is_err());
}

#[test]
fn no_second_source() {
    for i in 0..5 {
        let (mut c, g, v) = opened();
        c.advance(&who(1), observed(&v, &g, START + 5, true), START + 7)
            .unwrap();
        let mut h = vec![user(1)];
        deliver(&mut h, 1);
        match i {
            0 => h[2]["content"] = json!("page 2"),
            1 => h[2]["tool_call_id"] = json!("other"),
            2 => h[1]["tool_calls"][0]["id"] = json!("other"),
            3 => {
                h.pop();
            }
            _ => (),
        }
        assert!(c
            .advance(
                &who(1),
                issue(&g, &h, if i == 4 { None } else { Some("page 1") }),
                START + 8
            )
            .is_err());
    }
}

#[test]
fn aba_cannot_inherit_b_or_omit_original() {
    for k in 0..3 {
        let (mut a, mut b) = (Vec::new(), Vec::new());
        let mut c = controller();
        turn(&mut c, &mut a, 1);
        turn(&mut c, &mut b, 2);
        let now = START + 300;
        let grant = c.advance(&who(1), begin(3, now), now + 3).unwrap();
        match k {
            0 => a = b,
            1 => a.clear(),
            _ => a[2]["content"] = json!("changed"),
        }
        a.push(user(3));
        let cmd = issue(grant["grant"].as_str().unwrap(), &a, None);
        assert_eq!(c.advance(&who(1), cmd, now + 4), Err("history"));
    }
}

#[test]
fn reject_unauthorized_read_and_early_return() {
    let (mut c, g, v) = opened();
    assert!(c
        .advance(&who(1), observed(&v, &g, START + 5, false), START + 7)
        .is_err());
    let (mut c, g, _) = opened();
    let cmd = Command::Return {
        grant: g,
        history: "[]".to_owned(),
        answer: digest("text"),
        citation: None,
    };
    assert!(c.advance(&who(1), cmd, START + 7).is_err());
    let (mut a, mut b) = (Vec::new(), Vec::new());
    let mut c = controller();
    turn(&mut c, &mut a, 1);
    turn(&mut c, &mut b, 2);
    let now = START + 300;
    let grant = c.advance(&who(1), begin(3, now), now + 3).unwrap();
    a.push(user(3));
    let g = grant["grant"].as_str().unwrap();
    let d = c.advance(&who(1), issue(g, &a, None), now + 4).unwrap();
    assert!(c
        .advance(&who(1), observed(&d, g, now + 5, true), now + 7)
        .is_err());
}

#[test]
fn no_call_id_replay_between_owners() {
    let mut c = controller();
    turn(&mut c, &mut Vec::new(), 1);
    let now = START + 200;
    let v = c.advance(&who(2), begin(2, now), now + 3).unwrap();
    let g = v["grant"].as_str().unwrap();
    let permit = c
        .advance(&who(2), issue(g, &[user(2)], None), now + 4)
        .unwrap();
    let mut cmd = observed(&permit, g, now + 5, true);
    if let Command::Observe { result, .. } = &mut cmd {
        result.raw = result.raw.replace("opaque-2", "opaque-1");
        result.response = digest(&result.raw);
    }
    assert_eq!(c.advance(&who(2), cmd, now + 7), Err("replayed"));
}
