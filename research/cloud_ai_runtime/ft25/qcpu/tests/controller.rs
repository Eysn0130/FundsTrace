//! Independent synthetic protocol vectors. No model call or scored answer.
use ft25_qcpu::{capacity, Callback, Command, Controller, Delivery, Grant, LOAD};
use ft25_runtime::{
    authority::{Binding, Purpose, NS, RUNTIME},
    Checked,
};
use ft_lab::scheduler::{digest, Scope, Q};
use serde_json::{json, Value};

const T: u64 = 20 * NS;
const PID: u32 = 18;
const NAME: &str = "mcp__fundstrace__read_source_witness";
const ORIGINAL: &str = r#"{"rows":[{"amount":"9007199254740993.47","ccy":"EUR"}]}"#;
const BLIND: &str = "synthetic blind";
const INQUIRY: &str = "synthetic source check";
const ANSWER: &str = "synthetic response";

fn grant() -> Grant {
    let scope = Scope {
        session: 82,
        epoch: 1,
        case: 2,
        grant: 1,
        revision: 1,
        edition: 1,
        canvas: 0,
    };
    let packet = json!({"state":ORIGINAL,"questions":{"choice":{"type":"choice",
        "instructions":"read all","criteria":{"A":"left","B":"right"}}}})
    .to_string();
    let binding = Binding {
        scope,
        purpose: Purpose::Pair,
        source: digest(ORIGINAL),
        permission: String::new(),
        runtime: RUNTIME.to_owned(),
    };
    let mut g = Grant {
        binding,
        packet,
        pair: digest("two first votes"),
        origin_ns: NS,
        first_ns: 15 * NS,
        issued_ns: T,
    };
    g.binding.permission = g.key(&digest("boot"), &digest("release"), "stock");
    g
}

fn open(g: Grant) -> Checked<Controller> {
    Controller::open(g, &digest("boot"), &digest("release"), "stock", T)
}

fn start() -> Controller {
    let mut c = open(grant()).unwrap();
    c.attach(PID, T + 1).unwrap();
    c
}

fn action(c: &mut Controller, cmd: Command, ns: u64) -> Checked<Value> {
    let key = c.key().to_owned();
    c.apply(&key, cmd, ns)
}

fn stage(c: &mut Controller, text: &str, ns: u64) -> Value {
    action(
        c,
        Command::Stage {
            prompt: text.to_owned(),
            start_ns: ns,
        },
        ns,
    )
    .unwrap()
}

fn facts() -> String {
    let stamp = format!(
        "R-{}",
        digest(&format!("synthetic original {ORIGINAL}"))[..8].to_uppercase()
    );
    let original: Value = serde_json::from_str(ORIGINAL).unwrap();
    json!({"receipt":stamp,"original":original}).to_string()
}

fn call() -> Value {
    json!({"id":"opaque","type":"function","function":{"name":NAME,"arguments":r#"{"page":"R1"}"#}})
}

fn delivery() -> Delivery {
    Delivery {
        call_sha256: digest(&call().to_string()),
        facts_sha256: digest(&facts()),
    }
}

fn question(n: u8) -> Value {
    let prompt = if n == 1 { BLIND } else { INQUIRY };
    let mut q = json!({"model":Q,"messages":[{"role":"user","content":prompt}],"stream":true,
        "stream_options":{"include_usage":true},"store":false,"temperature":0,"seed":20261122,
        "cache_prompt":false,"chat_template_kwargs":{"enable_thinking":false},"max_tokens":256});
    let choice = json!({"type":"string","enum":["A","B"]});
    match n {
        1 => {
            q["json_schema"] = json!({"type":"object","properties":{"choice":choice},
            "required":["choice"],"additionalProperties":false})
        }
        2 => {
            q["tools"] = json!([{"type":"function","function":{"name":NAME,
                "description":"Read original synthetic source page R1. Return its exact source facts.",
                "parameters":{"type":"object","properties":{"page":{"type":"string","enum":["R1"]}},
                "required":["page"],"additionalProperties":false}}}]);
            q["parallel_tool_calls"] = json!(false);
        }
        3 => {
            q["messages"].as_array_mut().unwrap().extend([
                json!({"role":"assistant","content":null,
                "tool_calls":[call()]}),
                json!({"role":"tool","content":facts(),"tool_call_id":"opaque"}),
            ]);
            q["json_schema"] = json!({"type":"object","properties":{"choice":choice,
                "confidence":{"type":"number","minimum":0,"maximum":1},
                "citation":{"type":"string","enum":["R1"]},"receipt":{"type":"string"}},
                "required":["choice","confidence","citation","receipt"],"additionalProperties":false});
        }
        _ => panic!("step"),
    }
    q
}

fn issue(q: Value, d: Option<Delivery>) -> Command {
    Command::Issue {
        body: q.to_string(),
        delivery: d,
    }
}

fn frame(delta: Value, finish: Option<&str>) -> String {
    let part = json!({"id":"stream","model":Q,"choices":[{"index":0,"delta":delta,"finish_reason":finish}]});
    format!("data: {part}\n\n")
}

fn callback(dispatch: &Value, ns: u64) -> Callback {
    let usage = json!({"completion_tokens":11,"prompt_tokens":88,"total_tokens":99,"prompt_tokens_details":{"cached_tokens":0}});
    let tail = json!({"model":Q,"id":"stream","choices":[],"usage":usage});
    let mut raw = if dispatch["turn"] == "evidence" {
        let mut s = frame(
            json!({"tool_calls":[{"id":"opaque","index":0,"type":"function",
            "function":{"name":NAME,"arguments":"{"}}]}),
            None,
        );
        s.push_str(&frame(
            json!({"tool_calls":[{"index":0,"function":{"arguments":"\"page\": \"R1\"}"}}]}),
            Some("tool_calls"),
        ));
        s
    } else {
        frame(json!({"content":format!(" {ANSWER}\n")}), Some("stop"))
    };
    raw.push_str(&format!("data: {tail}\n\ndata: [DONE]\n\n"));
    let body = dispatch["body"].as_str().unwrap();
    Callback {
        ticket: dispatch["ticket"].as_str().unwrap().to_owned(),
        pid: PID,
        request: digest(body),
        bytes: body.len(),
        response: digest(&raw),
        raw,
        start_ns: ns,
        end_ns: ns + 1,
        usage,
        budget: json!({"window":16384,"estimate":9,"material":51,"reserved":256,
            "rendered":88,"prompt_sha256":digest("fully rendered")}),
    }
}

fn observe(r: Callback) -> Command {
    Command::Observe {
        result: Box::new(r),
    }
}
fn returned() -> Command {
    Command::Returned {
        answer: digest(ANSWER),
    }
}
fn first() -> (Controller, Value) {
    let mut c = start();
    stage(&mut c, BLIND, T + 2);
    let v = action(&mut c, issue(question(1), None), T + 3).unwrap();
    assert_eq!(v["body"], question(1).to_string());
    (c, v)
}

fn second() -> (Controller, Value, [String; 2]) {
    let (mut c, v) = first();
    let r = callback(&v, T + 4);
    let first = r.response.clone();
    let done = action(&mut c, observe(r), T + 6).unwrap();
    assert_eq!(done["payload"], digest(ANSWER));
    action(&mut c, returned(), T + 7).unwrap();
    let end = stage(&mut c, INQUIRY, T + 8);
    let v = action(&mut c, issue(question(2), None), T + 9).unwrap();
    let r = callback(&v, T + 10);
    let second = r.response.clone();
    let event = action(&mut c, observe(r), T + 12).unwrap();
    assert_eq!(event["payload"], delivery().call_sha256);
    (c, end, [first, second])
}

fn third() -> (Controller, Command) {
    let (mut c, _, [a, b]) = second();
    let v = action(&mut c, issue(question(3), Some(delivery())), T + 13).unwrap();
    let r = callback(&v, T + 14);
    let last = r.response.clone();
    action(&mut c, observe(r), T + 16).unwrap();
    action(&mut c, returned(), T + 17).unwrap();
    (
        c,
        Command::Readback {
            record: digest("unresolved readback"),
            responses: [a, b, last],
        },
    )
}

#[test]
fn complete_without_authority() {
    let (mut c, cmd) = third();
    let reply = action(&mut c, cmd, T + 18).unwrap();
    assert_eq!(reply["authority"], false);
    assert!(c.retired());
    assert!(action(&mut c, returned(), T + 19).is_err());
}

#[test]
fn no_synthetic_grant_can_run_as_registered() {
    assert!(grant().registered().is_err());
    let mut g = grant();
    g.binding.permission = g.key(&digest("boot"), &digest("release"), "unregistered");
    assert!(Controller::open(g, &digest("boot"), &digest("release"), "unregistered", T).is_err());
    let mut g = grant();
    g.binding.scope.epoch += 1;
    assert!(open(g).is_err());
    let mut g = grant();
    g.pair = digest("other first");
    assert!(open(g).is_err());
    for (boot, exe, mode) in [
        ("other", "release", "stock"),
        ("boot", "second", "stock"),
        ("boot", "release", "ik"),
    ] {
        assert!(Controller::open(grant(), &digest(boot), &digest(exe), mode, T).is_err());
    }
}

#[test]
fn source_or_scope_change() {
    let mut g = grant();
    g.binding.source = digest("different");
    g.binding.permission = g.key(&digest("boot"), &digest("release"), "stock");
    assert!(open(g).is_err());
    let mut g = grant();
    g.binding.runtime = digest("runtime");
    assert!(open(g).is_err());
    let mut c = start();
    assert_eq!(
        c.apply(&digest("old issuance"), Command::Cancel {}, T + 1),
        Err("stale")
    );
    assert!(c.retired());
}

#[test]
fn reserve_and_pressure() {
    assert!(capacity(13568, 0, 0).is_ok());
    assert!(capacity(13567, 0, 0).is_err());
    assert!(capacity(16384, 13000, 11000).is_ok());
    assert!(capacity(16384, 14336, 11520).is_ok());
    assert!(capacity(16384, 14337, 11521).is_err());
    assert!(capacity(16384, 14336, 11519).is_err());
    assert!(capacity(16384, 15361, 13000).is_err());
    assert!(capacity(16384, 1, 2).is_err());
    assert!(capacity(u64::MAX, u64::MAX, 0).is_err());
}

#[test]
fn late_load_and_second_worker() {
    let mut c = open(grant()).unwrap();
    assert!(c.attach(PID, T + LOAD).is_err());
    assert!(c.attach(PID, T).is_err());
    let mut c = start();
    assert!(c.attach(PID + 1, T + 2).is_err());
    let mut g = grant();
    g.origin_ns = u64::MAX;
    assert!(open(g).is_err());
}

#[test]
fn blind_cannot_request_a_tool_or_skip_rivals() {
    for (path, value) in [
        ("/messages/0/content", json!("prior answer")),
        ("/max_tokens", json!(257)),
        ("/json_schema/properties/choice/enum", json!(["A", "C"])),
        ("/cache_prompt", json!(true)),
    ] {
        let mut c = start();
        stage(&mut c, BLIND, T + 2);
        let mut q = question(1);
        *q.pointer_mut(path).unwrap() = value;
        assert!(action(&mut c, issue(q, None), T + 3).is_err());
    }
    let mut c = start();
    stage(&mut c, INQUIRY, T + 2);
    assert!(action(&mut c, issue(question(2), None), T + 3).is_err());
}

#[test]
fn no_parallel_call_or_retry() {
    let (mut c, v) = first();
    assert!(action(&mut c, issue(question(1), None), T + 4).is_err());
    assert!(action(&mut c, observe(callback(&v, T + 5)), T + 7).is_err());
    let (mut c, v) = first();
    action(&mut c, observe(callback(&v, T + 4)), T + 6).unwrap();
    assert!(action(&mut c, observe(callback(&v, T + 4)), T + 7).is_err());
}

#[test]
fn cutoff_and_clock_reversal() {
    let (mut c, v) = first();
    assert_eq!(v["until"], T + 3 + 240 * NS);
    assert_eq!(
        action(&mut c, observe(callback(&v, T + 4)), T + 3 + 240 * NS),
        Err("deadline")
    );
    let (mut c, v) = first();
    assert_eq!(
        action(&mut c, observe(callback(&v, T + 4)), T + 2),
        Err("deadline")
    );
    let (mut c, end, _) = second();
    let d = action(&mut c, issue(question(3), Some(delivery())), T + 190 * NS).unwrap();
    assert_eq!(d["until"], end["until"]);
    assert_eq!(d["until"], T + 8 + 360 * NS);
}

#[test]
fn any_callback_substitution() {
    for i in 0..8 {
        let (mut c, v) = first();
        let mut r = callback(&v, T + 4);
        match i {
            0 => r.ticket = digest("old"),
            1 => r.pid += 1,
            2 => r.request = digest("other body"),
            3 => r.bytes += 1,
            4 => r.response = digest("different bytes"),
            5 => r.start_ns = T,
            6 => r.end_ns = T + 7,
            _ => r.end_ns = r.start_ns,
        }
        assert_eq!(action(&mut c, observe(r), T + 6), Err("callback"));
    }
}

#[test]
fn deny_truncated_mixed_or_expanded_output() {
    use ft25_qcpu::unique_fields;
    assert!(unique_fields(br#"[{"id":1},{"id":2}]"#).is_ok());
    assert!(unique_fields(br#"[{"id":1,"\u0069d":2}]"#).is_err());
    for i in 0..12 {
        let (mut c, v) = first();
        let mut r = callback(&v, T + 4);
        match i {
            0 => r.raw = r.raw.replace("[DONE]", "{}"),
            1 => r.raw.push_str("data: [DONE]\n"),
            2 => r.raw = r.raw.replace("\"stop\"", "\"length\""),
            3 => r.raw = r.raw.replace(Q, "different"),
            4 => r.raw = r.raw.replace("\"content\"", "\"tool_calls\""),
            5 => r.raw = r.raw.replace(ANSWER, ""),
            6 => r.raw = r.raw.replacen("stream", "different", 1),
            7 => r.raw = r.raw.replace("data: [DONE]", ""),
            8 => {
                r.raw = r
                    .raw
                    .replacen("\"content\":", "\"reasoning\":\"other\",\"content\":", 1)
            }
            9 => r.raw = r.raw.replacen("\"index\":0", "\"index\":1,\"index\":0", 1),
            10 => {
                r.raw = r.raw.replace(
                    "\"cached_tokens\":0",
                    "\"cached_tokens\":1,\"cached_tokens\":0",
                )
            }
            _ => {
                r.raw = r
                    .raw
                    .replacen("\"content\":", "\"content\":\"other\",\"content\":", 1)
            }
        }
        r.response = digest(&r.raw);
        assert!(action(&mut c, observe(r), T + 6).is_err());
    }
}

#[test]
fn rendered_usage_and_cache_denials() {
    for i in 0..8 {
        let (mut c, v) = first();
        let mut r = callback(&v, T + 4);
        match i {
            0 => r.usage["prompt_tokens_details"]["cached_tokens"] = json!(1),
            1 => r.usage["prompt_tokens_details"] = Value::Null,
            2 => r.budget["rendered"] = json!(89),
            3 => r.budget["reserved"] = json!(128),
            4 => r.budget["window"] = json!(32768),
            5 => r.budget["estimate"] = json!(12033),
            6 => r.budget["material"] = json!(15617),
            _ => r.usage["completion_tokens"] = json!(257),
        }
        assert!(action(&mut c, observe(r), T + 6).is_err());
    }
}

#[test]
fn require_original_and_one_ordered_delivery() {
    for i in 0..8 {
        let (mut c, _, _) = second();
        let mut q = question(3);
        let mut d = delivery();
        match i {
            0 => d.call_sha256 = digest("other"),
            1 => d.facts_sha256 = digest("other"),
            2 => q["messages"][2]["content"] = json!(facts().replace(".47", ".48")),
            3 => q["messages"][1]["tool_calls"][0]["id"] = json!("new"),
            4 => q["messages"][0]["content"] = json!(BLIND),
            5 => q["messages"].as_array_mut().unwrap().swap(1, 2),
            6 => q = question(2),
            _ => (),
        }
        assert!(action(&mut c, issue(q, (i != 7).then_some(d)), T + 13).is_err());
    }
}

#[test]
fn cancel_and_withdraw_after_lookup() {
    for op in [Command::Cancel {}, Command::Withdraw {}] {
        let (mut c, _, _) = second();
        assert!(action(&mut c, op, T + 13).is_err());
        assert!(action(&mut c, issue(question(3), Some(delivery())), T + 14).is_err());
    }
}

#[test]
fn stale_return_and_reordered_readback() {
    let (mut c, v) = first();
    action(&mut c, observe(callback(&v, T + 4)), T + 6).unwrap();
    assert!(action(
        &mut c,
        Command::Returned {
            answer: digest("other")
        },
        T + 7
    )
    .is_err());
    let (mut c, mut command) = third();
    if let Command::Readback { responses, .. } = &mut command {
        responses.swap(0, 1);
    }
    assert_eq!(action(&mut c, command, T + 18), Err("readback"));
}

#[test]
fn separate_contexts_never_interchange() {
    let (mut c, v) = first();
    let mut r = callback(&v, T + 4);
    assert!(ft25_qcpu::chat_terminal(&r, false).is_err());
    r.budget["window"] = json!(32768);
    assert_eq!(
        ft25_qcpu::chat_terminal(&r, false).unwrap(),
        digest(&format!(" {ANSWER}\n"))
    );
    assert_eq!(action(&mut c, observe(r), T + 6), Err("usage"));
}
