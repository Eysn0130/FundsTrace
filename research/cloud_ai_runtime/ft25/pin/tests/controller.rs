//! Pure policy controls. Live mask inheritance has a separate probe.
use ft25_pin::{eligible, topology, Placement, CONTRACT, CPU, POLICIES, VERSION};
use ft25_placement::{Layout, Policy};
use serde_json::json;

fn host() -> Layout {
    Layout {
        policy: Policy::Packed,
        allowed: CPU.to_vec(),
        domains: vec![vec![0, 1], vec![2, 3], vec![4]],
        mask: vec![0, 1, 2, 3],
    }
}

#[test]
fn negotiated_only() {
    for name in [
        "", "spread", "packed", "two", "serial", "FAR0", "near", "near1 ", "far2",
    ] {
        assert!(Placement::parse(name).is_err());
    }
    for tag in POLICIES {
        let p = Placement::parse(tag).unwrap();
        assert_eq!(p.name(), tag);
        assert_eq!(p.mask(3), Err("slot"));
        assert_eq!(
            p.spawn(usize::MAX, || panic!("launch")),
            Err::<(), _>("slot")
        );
    }
}

#[test]
fn topology_requires_reciprocal_complete_membership() {
    let mut h = host();
    assert!(topology(&CPU, &h.domains).is_ok());
    assert!(topology(&[0, 1, 2, 3], &h.domains).is_err());
    assert!(topology(&[0, 1, 2, 3, 4, 5], &h.domains).is_err());
    assert!(topology(&[1, 0, 2, 3, 4], &h.domains).is_err());
    h.domains[0].push(3);
    assert!(Placement::Ambient.record(&h).is_err());
    assert!(topology(&CPU, &[vec![0, 1], vec![2], vec![3, 4]]).is_err());
}

#[test]
fn independent_table() {
    let expected = [
        ("near0", [4, 0, 1]),
        ("near1", [4, 3, 2]),
        ("far0", [4, 0, 2]),
        ("far1", [4, 3, 1]),
    ];
    for (tag, ids) in expected {
        let p = Placement::parse(tag).unwrap();
        let specification = p.record(&host()).unwrap();
        assert_eq!(specification["registration"], CONTRACT);
        assert_eq!(specification["schema"], VERSION);
        for (slot, n) in ids.into_iter().enumerate() {
            assert_eq!(p.mask(slot).unwrap(), &[n]);
            assert_eq!(specification["masks"][slot], json!([n]));
        }
    }
    for i in 0..3 {
        assert_eq!(Placement::Ambient.mask(i).unwrap(), &CPU);
    }
}

#[test]
fn no_guess_on_unverified_process() {
    let p = Placement::Far0;
    for v in [
        json!(null),
        json!({"generation":1,"adapter":"3","worker":{"pid":7}}),
        json!({"generation":1,"adapter":1,"worker":{"pid":3}}),
        json!({"generation":2,"adapter":5,"worker":{"pid":3}}),
        json!({"generation":1,"adapter":4,"worker":{"pid":4}}),
        json!({"generation":1,"adapter":4,"worker":{"pid":-2}}),
        json!({"generation":1,"adapter":4,"worker":{"pid":2147483648_u64}}),
    ] {
        assert!(p.observe(0, &v).is_err());
    }
    assert_eq!(eligible(u64::MAX), Err("tid"));
}
