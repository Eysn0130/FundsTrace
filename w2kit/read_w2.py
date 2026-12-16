"""Item 7, read on the acceptance PC: the audit log, the DNS client log and pktmon, by time window.

    python read_w2.py <run folder>

Writes <run>/item7.json. Reads only files of this run. Verdicts:
  1 the audit log reaches back before the first round;
  2 the deliberate probes from inside left 5157 events (the observation works);
  3 the review Node's allowed connections went to loopback only, never elsewhere;
  4 outside the deliberate probe windows, the review Node made no blocked attempt but the self-check's
    fixed ones (loopback canaries and the test address on 443);
  5 the review Node started no process;
  6 the test address saw packets only while the outside controls ran, none while anything ran inside;
  7 the inside probe's unique DNS name never reached the DNS client; the outside one did.
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

TEST = "203.0.113.7"
REVIEW = "fundstrace-review-node.exe"


def utc(text):
    text = text.replace("Z", "+00:00")
    value = datetime.fromisoformat(text)
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def events(path):
    if not path.exists():
        return []
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        f"Get-WinEvent -Path '{path}' -Oldest | ForEach-Object {{"
        "$x=[xml]$_.ToXml(); $d=[ordered]@{}; foreach($n in $x.Event.EventData.Data){$d[[string]$n.Name]=[string]$n.'#text'};"
        "[ordered]@{id=$_.Id; t=$_.TimeCreated.ToUniversalTime().ToString('o'); d=$d; m=[string]$_.Message} | ConvertTo-Json -Compress }")
    done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    rows = []
    for line in done.stdout.splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return rows


def within(time, windows):
    return any(start <= time <= end for start, end in windows)


def main():
    run = Path(sys.argv[1])
    summary = json.loads(run.joinpath("summary.json").read_text(encoding="utf-8-sig"))
    rounds = {name: json.loads(run.joinpath(name, "matrix.json").read_text(encoding="utf-8"))
              for name in ("fw-on", "fw-off", "fw-policy") if run.joinpath(name, "matrix.json").exists()}
    inside = [(utc(r["inside_window"]["start_utc"]), utc(r["inside_window"]["end_utc"])) for r in rounds.values()]
    outside = [(utc(r["outside_window"]["start_utc"]), utc(r["outside_window"]["end_utc"])) for r in rounds.values()]
    images = run.joinpath("fw-on", "images.json")
    if images.exists():
        window = json.loads(images.read_text(encoding="utf-8"))["window"]
        inside.append((utc(window["start_utc"]), utc(window["end_utc"])))
    first = min(utc(summary["fw_on"]["start_utc"]), *(start for start, _ in inside)) if inside else utc(summary["fw_on"]["start_utc"])

    security = events(run / "security.evtx")
    verdict, facts = {}, {}
    times = [utc(row["t"]) for row in security]
    facts["security_events"] = len(security)
    verdict["1_log_reaches_first_round"] = bool(times) and min(times) <= first

    def review(row):
        return REVIEW in row["d"].get("Application", "").lower() or REVIEW in row["d"].get("NewProcessName", "").lower()

    blocked = [row for row in security if row["id"] == 5157 and review(row)]
    allowed = [row for row in security if row["id"] == 5156 and review(row)]
    in_probe = [row for row in blocked if within(utc(row["t"]), inside)]
    facts["blocked_in_probe_windows"] = len(in_probe)
    verdict["2_probes_left_5157"] = len(in_probe) > 0

    def loopback(address):
        return address.startswith("127.") or address in ("::1",) or address.startswith("::ffff:127.")

    off_loop = [row for row in allowed if not loopback(row["d"].get("DestAddress", ""))]
    facts["allowed_by_destination"] = {}
    for row in allowed:
        key = ("loopback" if loopback(row["d"].get("DestAddress", "")) else "other") + "|" + row["d"].get("Direction", "")
        facts["allowed_by_destination"][key] = facts["allowed_by_destination"].get(key, 0) + 1
    verdict["3_allowed_only_loopback"] = not off_loop

    def self_check(row):
        address, port = row["d"].get("DestAddress", ""), row["d"].get("DestPort", "")
        return loopback(address) or (address == TEST and port == "443")

    stray = [row for row in blocked if not within(utc(row["t"]), inside) and not self_check(row)]
    facts["stray_blocked"] = [{"t": row["t"], "dest": row["d"].get("DestAddress"), "port": row["d"].get("DestPort")}
                              for row in stray[:20]]
    verdict["4_no_unintended_blocked_attempt"] = not stray

    children = [row for row in security if row["id"] == 4688 and REVIEW in row["d"].get("ParentProcessName", "").lower()]
    facts["processes_started_by_review_node"] = len(children)
    verdict["5_review_node_started_nothing"] = not children

    packets = []
    text = run / "pktmon.txt"
    if text.exists():
        stamp = re.compile(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2}(?:\.\d+)?)")
        for line in text.read_text(encoding="utf-8", errors="replace").splitlines():
            if TEST in line and (found := stamp.search(line)):
                local = datetime.fromisoformat(f"{found.group(1)}T{found.group(2)[:15]}")
                packets.append(local.astimezone(timezone.utc))
    facts["test_address_packets"] = len(packets)
    facts["test_address_packets_inside_windows"] = sum(within(p, inside) for p in packets)
    facts["test_address_packets_outside_windows"] = sum(within(p, outside) for p in packets)
    verdict["6_no_test_packet_while_inside"] = facts["test_address_packets_inside_windows"] == 0 and bool(packets)

    dns = events(run / "dns-client.evtx")
    names = {name: r["inside"].get("dns_name") for name, r in rounds.items()}
    outside_names = {name: r.get("outside_dns_name") for name, r in rounds.items()}
    text_dns = "\n".join(row["m"] + json.dumps(row["d"], ensure_ascii=False) for row in dns)
    facts["dns_events"] = len(dns)
    facts["inside_names_seen"] = {name: bool(value) and value in text_dns for name, value in names.items()}
    facts["outside_names_seen"] = {name: bool(value) and value in text_dns for name, value in outside_names.items()}
    # The log must show the outside name (it works) and never the inside one.
    verdict["7_inside_name_never_queried"] = (any(facts["outside_names_seen"].values())
                                              and not any(facts["inside_names_seen"].values()))
    verdict["pass"] = all(verdict.values())
    run.joinpath("item7.json").write_text(json.dumps({"verdict": verdict, "facts": facts}, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(verdict, ensure_ascii=False))


if __name__ == "__main__":
    main()
