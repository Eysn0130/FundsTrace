"""Item 7, read on the acceptance PC: the audit log, the DNS client log and pktmon, by time window.

    python read_w2.py <run folder>

Writes <run>/item7.json. Reads only files of this run. Verdicts:
  1 the audit log reaches back before the first round;
  2 the deliberate probes from inside left 5157 events (the observation works);
  3 the review Node's allowed connections stayed on this machine (loopback or its own interface addresses);
  4 outside the deliberate probe windows, the review Node made no blocked attempt but the self-check's
    fixed ones (loopback canaries, the test address on 443, its in-process DNS lookup on port 53);
  5 the review Node started no process outside the fail-fast window (where WER answers a crash);
  6 the test address saw packets only while the outside controls ran, none while anything ran inside;
  7 the inside probe's unique DNS name was never handled by the DNS client service and never left in an
    allowed packet (in-process attempts are blocked, item 3 and 4); the outside one reached the service.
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
        "[ordered]@{id=$_.Id; pid=$_.ProcessId; t=$_.TimeCreated.ToUniversalTime().ToString('o'); d=$d; m=[string]$_.Message} | ConvertTo-Json -Compress }")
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


def pcapng_times(path):
    """First-packet times (UTC) of every flow in a pcapng file; pktmon's filter kept the test address only."""
    import struct
    if not path.exists():
        return []
    data, at, flows, resolution = path.read_bytes(), 0, {}, {}
    order = "<"
    while at + 12 <= len(data):
        kind, length = struct.unpack_from(order + "II", data, at)
        if kind == 0x0A0D0D0A:
            order = "<" if data[at + 8:at + 12] == b"\x4d\x3c\x2b\x1a" else ">"
            kind, length = struct.unpack_from(order + "II", data, at)
        elif kind == 1:  # interface description: default resolution microseconds
            index, units, option = len(resolution), 1e-6, at + 16
            while option + 4 <= at + length - 4:
                code, size = struct.unpack_from(order + "HH", data, option)
                if code == 0:
                    break
                if code == 9:
                    value = data[option + 4]
                    units = 2.0 ** -(value & 0x7F) if value & 0x80 else 10.0 ** -value
                option += 4 + (size + 3) // 4 * 4
            resolution[index] = units
        elif kind == 6:  # enhanced packet
            interface, high, low, captured = struct.unpack_from(order + "IIII", data, at + 8)
            seconds = ((high << 32) | low) * resolution.get(interface, 1e-6)
            packet = data[at + 28:at + 28 + captured]
            # A flow is judged by its first packet: a retransmission of an outside control can fall just
            # after the next window opened. pktmon logs one packet at several components; a flow counts once.
            flow = packet[26:38] if len(packet) >= 38 and packet[12:14] == b"\x08\x00" else packet[:64]
            if flow not in flows:
                flows[flow] = datetime.fromtimestamp(seconds, tz=timezone.utc)
        if length < 12:
            break
        at += length
    return sorted(flows.values())


def within(time, windows):
    return any(start <= time <= end for start, end in windows)


def main():
    run = Path(sys.argv[1])
    summary = json.loads(run.joinpath("summary.json").read_text(encoding="utf-8-sig"))
    rounds = {name: json.loads(run.joinpath(name, "matrix.json").read_text(encoding="utf-8"))
              for name in ("fw-on", "fw-off", "fw-policy", "fw-on-relaxed") if run.joinpath(name, "matrix.json").exists()}
    inside = [(utc(r["inside_window"]["start_utc"]), utc(r["inside_window"]["end_utc"])) for r in rounds.values()]
    outside = [(utc(r["outside_window"]["start_utc"]), utc(r["outside_window"]["end_utc"])) for r in rounds.values()]
    for images in (run.joinpath("fw-on", "images.json"), run.joinpath("fw-on-relaxed", "images.json")):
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

    own = {address for r in rounds.values() for address in r.get("nic_addresses", [])}

    def loopback(address):
        return (address.startswith("127.") or address in ("::1",) or address.startswith("::ffff:127.")
                or address in own)

    off_loop = [row for row in allowed if not loopback(row["d"].get("DestAddress", ""))]
    facts["allowed_by_destination"] = {}
    for row in allowed:
        key = ("loopback" if loopback(row["d"].get("DestAddress", "")) else "other") + "|" + row["d"].get("Direction", "")
        facts["allowed_by_destination"][key] = facts["allowed_by_destination"].get(key, 0) + 1
    verdict["3_allowed_only_loopback"] = not off_loop

    def self_check(row):
        address, port = row["d"].get("DestAddress", ""), row["d"].get("DestPort", "")
        return loopback(address) or (address == TEST and port == "443") or port == "53"

    stray = [row for row in blocked if not within(utc(row["t"]), inside) and not self_check(row)]
    facts["stray_blocked"] = [{"t": row["t"], "dest": row["d"].get("DestAddress"), "port": row["d"].get("DestPort")}
                              for row in stray[:20]]
    verdict["4_no_unintended_blocked_attempt"] = not stray

    failfast = summary.get("failfast_window") or {}
    crash_window = ([(utc(failfast["start_utc"]), utc(failfast["end_utc"]))] if failfast.get("end_utc") else [])
    children = [row for row in security if row["id"] == 4688 and REVIEW in row["d"].get("ParentProcessName", "").lower()
                and not within(utc(row["t"]), crash_window)]
    facts["processes_started_by_review_node"] = len(children)
    verdict["5_review_node_started_nothing"] = not children

    packets = pcapng_times(run / "pktmon.pcapng")
    facts["test_address_packets"] = len(packets)
    facts["test_address_packets_inside_windows"] = sum(within(p, inside) for p in packets)
    facts["test_address_packets_outside_windows"] = sum(within(p, outside) for p in packets)
    verdict["6_no_test_packet_while_inside"] = facts["test_address_packets_inside_windows"] == 0 and bool(packets)

    dns = events(run / "dns-client.evtx")
    names = {name: r["inside"].get("dns_name") for name, r in rounds.items()}
    outside_names = {name: r.get("outside_dns_name") for name, r in rounds.items()}
    service = str(summary.get("dnscache_pid"))
    by_service = [row for row in dns if str(row.get("pid")) == service]
    text_service = "\n".join(row["m"] + json.dumps(row["d"], ensure_ascii=False) for row in by_service)
    text_all = "\n".join(row["m"] + json.dumps(row["d"], ensure_ascii=False) for row in dns)
    facts["dns_events"] = len(dns)
    facts["inside_names_by_service"] = {name: bool(value) and value in text_service for name, value in names.items()}
    facts["inside_names_in_process"] = {name: bool(value) and value in text_all for name, value in names.items()}
    facts["outside_names_by_service"] = {name: bool(value) and value in text_service for name, value in outside_names.items()}
    allowed_dns = [row for row in allowed if row["d"].get("DestPort") == "53" and not loopback(row["d"].get("DestAddress", ""))]
    facts["allowed_dns_from_review_node"] = len(allowed_dns)
    # The service must show the outside name (the observation works) and never the inside one.
    verdict["7_inside_name_never_left"] = (any(facts["outside_names_by_service"].values())
                                           and not any(facts["inside_names_by_service"].values()) and not allowed_dns)
    verdict["pass"] = all(verdict.values())
    run.joinpath("item7.json").write_text(json.dumps({"verdict": verdict, "facts": facts}, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(verdict, ensure_ascii=False))


if __name__ == "__main__":
    main()
