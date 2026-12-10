import io, zipfile
from test_feedback31_reference import payload
from test_uniform37_reference import COLUMNS
from test_identity_complement import uniform_rows
def test_probe(client, make_case):
    raw = payload(uniform_rows(), COLUMNS, "csv")
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as t: t.writestr("feedback.csv", raw)
    for carrier in ("zip", "directory"):
        case = make_case(carrier)
        base = f"/api/v1/cases/{case}/imports"
        if carrier == "directory":
            r = client.post(base + "/directory/preview", files=[("files", ("feedback.csv", raw))])
        else:
            r = client.post(base + "/preview", files={"file": ("c.zip", z.getvalue())})
        v = r.json(); s = v["table_summary"]
        print("PROBE", carrier, s["profile"], s["reason_counts"], [e.get("basis") for e in s["mapping_evidence"] if e.get("field") in ("self_account","self_card")])
        for ex in s.get("unresolved_examples", [])[:2]: print("PROBE ex", ex["reason_code"], ex.get("details", {}).get("validation_issues"))
