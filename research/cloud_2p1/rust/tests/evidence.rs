//! Exercise the public request interface with independent synthetic originals.
//! The application is responsible for the external inventory and write grants.
use fundstrace_evidence::{Request, evaluate};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};

fn source(csv: &str) -> Value {
    json!({"csv":csv, "sha256":format!("{:x}",Sha256::digest(csv.as_bytes()))})
}

fn ask(payload: Value) -> Value {
    evaluate(serde_json::from_value::<Request>(payload).unwrap())
}

fn denied(value: Value) {
    assert_eq!(value["status"], "withheld");
    assert!(value["reason"].is_string());
    assert!(value.get("proof").is_none());
}

const BOOK: &str = "交易时间,交易金额,本账借贷标记,余额,本方账号,币种,交易前账面余额\n\
2025-09-01 09:10:05,9007199254740993.01,贷,9007199254740993.01,000013,CNY,0.00\n\
2025-09-01 09:10:07,3.01,贷,13.02,000013,USD,10.01\n\
2025-09-01 09:10:06,0.01,借,9007199254740993.00,000013,CNY,9007199254740993.01\n\
2025-09-01 09:10:06,1.01,借,10.01,000013,USD,11.02\n\
2025-09-01 09:10:07,0.03,贷,9007199254740993.03,000013,CNY,9007199254740993.00\n\
2025-09-01 09:10:05,2.01,贷,11.02,000013,USD,9.01\n";

#[test]
fn opposite_order_same_account_full_partition_or_nothing() {
    let check = |raw: &str| ask(json!({"kind":"direction","source":source(raw)}));
    let verified = check(BOOK);
    let proof = &verified["proof"];
    assert_eq!(proof["rows"], 6);
    assert_eq!(proof["chains"][0]["physical"], json!([2, 4, 6]));
    assert_eq!(proof["chains"][1]["physical"], json!([3, 5, 7]));
    assert_eq!(
        proof["totals"],
        json!({"CNY":"9007199254740993.05","USD":"6.03"})
    );
    for (original, mutation) in [
        ("USD,9.01", "USD,9.02"),
        ("01,贷,11.02", "01,借,11.02"),
        ("USD,11.02", "CNY,11.02"),
        ("0.03,贷", "0.030,贷"),
        ("000013,CNY,0.00", "13,CNY,0.00"),
        ("09:10:05,2.01", "09:10:06,2.01"),
    ] {
        let changed = BOOK.replace(original, mutation);
        assert_ne!(changed, BOOK);
        denied(check(&changed));
    }
}

#[test]
fn request_cannot_supply_a_choice_or_replace_an_original() {
    let mut packet = json!({"kind":"direction","source":source(BOOK)});
    packet["source"]["csv"] = json!(BOOK.replace("000013", "000019"));
    assert_eq!(ask(packet.clone())["reason"], "source_digest");
    packet["candidate"] = json!("direction");
    assert!(serde_json::from_value::<Request>(packet).is_err());
    let duplicate = format!(
        r#"{{"kind":"direction","source":{},"source":{}}}"#,
        source(BOOK),
        source(BOOK)
    );
    assert!(serde_json::from_str::<Request>(&duplicate).is_err());
}

const ISSUER: &str = "交易时间,本方账号,对方账号,借贷标志,交易金额,余额,币种,交易流水号,参考号机构,参考号渠道,参考号业务域,跨账簿事件参考号,本方户名,对方户名,摘要\n";
fn entry(when: &str, event: u32, charge: bool) -> String {
    let (own, other, sign) = if charge {
        ("SYN-A", "SYN-B", "借")
    } else {
        ("SYN-B", "SYN-A", "贷")
    };
    format!(
        "{when},{own},{other},{sign},26.31,,USD,SYN-TX-{event:06},SYN-BANK,SYN-CLEAR,SYN-PAY,SYN-REF-{event:06},Holder-{own},Holder-{other},转账\n"
    )
}

#[test]
fn every_permutation_explains_every_other_credit() {
    let debit = ISSUER.to_owned() + &entry("2024-02-29 23:59:44", 31, true);
    let credits = [
        entry("2024-02-29 23:59:45", 18, false),
        entry("2024-03-01 00:01:44", 31, false),
        entry("2024-03-01 00:01:42", 579, false),
        entry("2024-02-29 23:59:48", 6, false),
    ];
    for payer in 0..=1 {
        for a in 0..4 {
            for b in 0..4 {
                for c in 0..4 {
                    if a == b || a == c || b == c {
                        continue;
                    }
                    let order = [a, b, c, 6 - a - b - c];
                    let mut book = ISSUER.to_owned();
                    for n in order {
                        book.push_str(&credits[n]);
                    }
                    let mut sources = [source(&debit), source(&book)];
                    sources.swap(0, payer);
                    let result = ask(json!({"kind":"issuer","sources":sources}));
                    let proof = &result["proof"];
                    let receiver = order.iter().position(|n| *n == 1).unwrap() + 2;
                    assert_eq!(proof["receiver"], json!([1 - payer, receiver]));
                    assert_eq!(proof["payer"], json!([payer, 2]));
                    assert_eq!(proof["amount"], "26.31");
                    assert_eq!(proof["total"], "105.24");
                    let other: Vec<_> = (2..6)
                        .filter(|n| *n != receiver)
                        .map(|n| json!([1 - payer, n]))
                        .collect();
                    assert_eq!(
                        proof["excluded"]
                            .as_array()
                            .unwrap()
                            .iter()
                            .map(|v| v["position"].clone())
                            .collect::<Vec<_>>(),
                        other
                    );
                }
            }
        }
    }
}

#[test]
fn exact_minute_boundary_and_an_unexplained_rival() {
    let debit = source(&(ISSUER.to_owned() + &entry("2024-02-29 23:59:44", 31, true)));
    let matching = entry("2024-03-01 00:01:44", 31, false);
    let other = entry("2024-03-01 00:01:45", 32, false);
    let check = |row: &str, rival: &str| {
        ask(json!({"kind":"issuer","sources":[debit,source(&(ISSUER.to_owned()+row+rival))]}))
    };
    assert_eq!(check(&matching, &other)["status"], "supported");
    for rival in [
        other.replace("SYN-BANK", "UNRELATED"),
        other.replace("SYN-TX-000032", "SYN-TX-000031"),
        other.replace("000032", "000031"),
        other.replace("USD", "CNY"),
        other.replace("26.31", "26.30"),
        other.replace("00:01:45", "00:01:44"),
        other.replace("SYN-REF-000032", ""),
    ] {
        denied(check(&matching, &rival));
    }
    for when in [
        "2024-02-29 23:59:43",
        "2024-03-01 00:01:45",
        "2024-03-01 00:01",
    ] {
        denied(check(
            &entry(when, 31, false),
            &other.replace("00:01:45", "00:01:46"),
        ));
    }
}

const LEDGER: &str = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,余额,摘要\n\
2025-02-01 14:10:11,00027,A,00031,B,出,1.00,CNY,65.05,转账\n\
2025-02-03 08:05:55,00027,A,00035,C,进,0.02,CNY,65.07,转账\n\
2025-02-03 08:05:56,00027,A,00051,D,出,65.07,CNY,0.00,转账\n";

#[test]
fn distinct_source_share_with_a_large_clearing_debit() {
    let ids = json!(["00011", "00012"]);
    let check = |raw: &str, manifest: Value| {
        ask(json!({"kind":"window","source":source(raw),"ids":ids,"manifest":manifest}))
    };
    let result = check(LEDGER, ids.clone());
    let proof = &result["proof"];
    assert_eq!(proof["basis"], "balance_cleared");
    assert_eq!(proof["kind"], "destination");
    assert_eq!(proof["targets"][0]["amount"], "65.07");
    assert_eq!(proof["targets"][0]["bounds"], json!(["0.02", "0.02"]));
    assert_eq!(proof["targets"][0]["bounds"], proof["joint"]);
    let one_cent = LEDGER.replace("65.07,CNY,0.00", "65.06,CNY,0.01");
    let mixed = check(&one_cent, ids.clone());
    assert_eq!(mixed["proof"]["kind"], "range");
    assert_eq!(mixed["proof"]["joint"], json!(["0.01", "0.02"]));
    assert!(mixed["proof"].get("basis").is_none());
    for manifest in [
        json!(["00011"]),
        json!(["11", "12"]),
        json!(["00012", "00011"]),
        json!(["00011", "00011"]),
    ] {
        denied(check(LEDGER, manifest));
    }
    denied(check(&LEDGER.replace("65.05", "65.04"), ids.clone()));
}
