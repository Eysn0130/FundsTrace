"""Checks shared by the set runner and the practice report. No model, truth lookup or business write."""
import json
from pathlib import Path

FILE_SECONDS = 600
DECISION_SECONDS = 7200


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON field")
        result[key] = value
    return result


def cut_path(path, line):
    return path.with_name(f"{path.name}.cut-{line}")


def records(path, *, recovered=False):
    """Only skip a torn row that the restart preserved byte for byte at that line. Inputs are always strict."""
    if not path.exists():
        return []
    rows = []
    for number, line in enumerate(path.read_bytes().split(b"\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=_unique_keys)
        except (json.JSONDecodeError, UnicodeError):
            cut = cut_path(path, number)
            if recovered and cut.is_file() and cut.read_bytes() == line:
                continue
            raise ValueError("invalid JSON row") from None
        if not isinstance(row, dict):
            raise ValueError("expected JSON objects")
        rows.append(row)
    return rows


def valid_id(name):
    return type(name) is int or isinstance(name, str) and bool(name.strip())


def unique(rows):
    """Cases use their own id as a folder name, so 1 and '1' also collide."""
    found, names = {}, set()
    for row in rows:
        name = row.get("id")
        if not valid_id(name) or str(name) in names:
            raise ValueError("invalid or duplicate question id")
        names.add(str(name))
        found[name] = row
    return found


def seal_files(folder):
    """The three documented seal formats. Duplicated paths cannot give competing proofs."""
    try:
        listed = json.loads((folder / "seal.json").read_bytes(), object_pairs_hook=_unique_keys)
        listed = listed.get("files", listed) if isinstance(listed, dict) else listed
        pairs = listed.items() if isinstance(listed, dict) else ((item["path"], item["sha256"]) for item in listed)
        files = {}
        for name, digest in pairs:
            if not isinstance(name, str) or name in files or not (folder / name).resolve().is_relative_to(folder.resolve()):
                raise ValueError
            files[name] = str(digest).lower()
        return files
    except (KeyError, TypeError, ValueError, OSError):
        raise SystemExit("seal.json: invalid or duplicate file entry; nothing was run") from None


def check_questions(questions, kind, files):
    """Before selecting a range, bind every question and its inputs to the same local seal."""
    if not files or "questions.jsonl" not in files:
        raise SystemExit("seal.json must cover questions.jsonl and every question file; nothing was run")
    if not questions:
        raise SystemExit("empty question set; nothing was run")
    unique(questions)
    seen = set()
    for at, row in enumerate(questions, 1):
        name = str(row["id"])
        if name in (".", "..") or "/" in name or "\\" in name:
            raise ValueError("invalid question id")
        if kind == "import-party":
            if not isinstance(row.get("first"), list) or "table" not in row or set(row) & {"files", "credits", "books"}:
                raise ValueError("wrong question kind")
            inputs = [*row["first"], row["table"]]
        else:
            inputs = row.get("files")
            if (not isinstance(inputs, list) or not inputs or not isinstance(row.get("books"), list)
                    or not isinstance(row.get("credits"), list) or set(row) & {"first", "table"}
                    or any(not isinstance(place, list) or len(place) != 2 or place[0] not in inputs
                           or type(place[1]) is not int or place[1] < 1 for place in row["credits"])):
                raise ValueError("invalid number question")
        if any(not isinstance(item, str) or not item or Path(item).is_absolute() or ".." in Path(item).parts for item in inputs):
            raise ValueError("invalid question file")
        paths = [f"cases/{name}/{item}" for item in inputs]
        if any(path not in files for path in paths):
            raise SystemExit(f"seal.json: missing file for question {at}; nothing was run")
        # Identical files may support different questions (e.g. different credits). The id itself is not evidence.
        identity = (json.dumps({k: v for k, v in row.items() if k != "id"}, sort_keys=True),
                    tuple(files[path] for path in paths))
        if identity in seen:
            raise ValueError("duplicate question")
        seen.add(identity)


def party_column(entry):
    """Missing, foreign and null are three distinct cases. Booleans are not column numbers."""
    if "column" not in entry or "joined" in entry or "routes" in entry:
        raise ValueError("expected an import-party column")
    value = entry["column"]
    if value is not None and (type(value) is not int or value < 1):
        raise ValueError("invalid column number")
    return value


def verified_column(offers, attempts):
    """A live suggestion and the same question's whole-column proof, never authority to write."""
    if len(offers) != 1:
        return None
    offer = offers[0]
    column = party_column(offer)
    matching = [row for row in attempts if row["position"] == f"c{column}" and row["counts"].get("party_question")]
    if (column is None or offer.get("basis") != "model_header_choice" or not offer.get("receipt_matches")
            or offer.get("admission") not in ("auto", "confirm_required") or len(matching) != 1):
        return None
    row = matching[0]
    counts = row["counts"]
    if (row["outcome"] == "suggested" and row["gate_passed"] and counts.get("claim_supported") == 1
            and not counts.get("review_recovered") and counts.get("review_path_accepts", 1) == 1):
        return column
    return None


def offer_only(offer, attempts):
    """Whether a staged suggestion came from a review whose basis allows an offer and nothing more, also once its unit is
    measured (`review_path_offer_only`). The case is answered: the program gives no column, also where
    both first models agreed. Only with `heading_meaning.AGREEMENT_WRITES` on, which the product has off, would their
    agreement be the suggestion's own ground ("first_vote_unmeasured"); then only an accepted review verifies it."""
    return offer.get("receipt_matches") is True and offer.get("agreement") in ("review_vote_unmeasured", "review_basis_offer_only") and any(
        row["position"] == f"c{offer['column']}" and row["counts"].get("review_path_offer_only") for row in attempts)


class Ineligible(ValueError):
    def __init__(self, code, ids=()):
        super().__init__(code)
        self.ids = list(ids)


def _check(condition, code):
    if not condition:
        raise Ineligible(code)


def _setting(run):
    return {key: value for key, value in run.items() if key not in ("range", "looked")}


def _plain(row):
    return None if row is None else {key: value for key, value in row.items() if key != "id"}


def _answer(row, kind):
    if row is None:
        return
    _check(row["path"] in ("first", "review", None) and row["asked"] is (row["path"] is not None), "answer_path")
    if kind == "import-party":
        party_column(row)
    else:
        _check("column" not in row and isinstance(row["joined"], list) and isinstance(row["routes"], list), "number_answer")


def _proof(detail, answer, review, kind):
    """Consistency of the finished program and review records. The independent keeper still grades both."""
    _answer(answer, kind)
    _answer(review, kind)
    path = detail.get("review_path") or {}
    accepted, refused = path.get("accepts"), path.get("said_no")
    reasons = path.get("reasons", [])
    _check(not (accepted and (refused or reasons)), "conflicting_review")
    if refused:
        _check(accepted is False and refused is True and reasons
               and set(reasons) <= {"review_disagree", "review_abstained"}, "conflicting_refusal")
    _check((review is not None) == bool(accepted or refused), "review_line_wrong")
    if review is not None:
        _check(review["path"] == "review", "review_line_wrong")
    if answer["path"] == "review" or detail.get("looks") or detail.get("reviews"):
        _check(path and type(accepted) is bool, "review_not_recorded")
    if kind == "number" and accepted:
        _check(review == answer, "number_review_mismatch")
    if kind == "import-party":
        recorded = detail["import_evidence"]
        offers = [one for one in detail["decisions"] if one["field"] == "counter_account" and one["status"] == "suggested"]
        verified = verified_column(offers, detail["attempts"])
        _check(recorded["readback"] is True and recorded["verified_column"] == verified
               and recorded["keeper_only"] is (verified is not None)
               and (not offers or not recorded["rule_column"]
                    and (verified is not None or all(offer_only(one, detail["attempts"]) for one in offers)))
               and answer["column"] == (verified or recorded["rule_column"]), "column_evidence")
        if verified is not None:
            _check(accepted is True and any(item["position"] == f"c{verified}" and item["counts"].get("review_path_accepts") == 1
                                           for item in detail["attempts"]), "missing_review_proof")
        if review is not None:
            _check((review["column"] is not None) == bool(accepted)
                   and (not accepted or review["column"] == verified), "review_column_wrong")


def look_yes(detail, start):
    return detail["start"].get("backend") == start and any(passed is True for passed, _ in detail["gates"])


def _history(events, setting, ids):
    """Index by pass, original id and attempt. An interrupted ask remains an ask, including before a restart."""
    positions = {name: at for at, name in enumerate(ids, 1)}
    asks, ends, sequence, answered, targets = {}, {}, {}, set(), set()
    current = None
    for event in events:
        if event["event"] == "run":
            current = event["run"]
            _check(event["ids"] == ids and _setting(current) == setting, "another_setting")
            first, last = current["range"]
            _check(event["range"] == [first, last] and 1 <= first <= last <= len(ids), "wrong_range")
            passed = "looked" if current.get("looked") else "first" if current["first_only"] else "counted"
            if passed == "looked":
                group = set(event["targets"])
                _check(len(group) == len(event["targets"]) and group <= set(ids[first - 1:last]), "look_targets")
                targets.update(group)
            continue
        name, attempt = event["id"], event["attempt"]
        key = event["pass"], name, attempt
        item = key[:2]
        _check(current and valid_id(name) and name in positions and type(attempt) is int, "unknown_attempt")
        if event["event"] == "ask":
            _check(first <= positions[name] <= last and event["pass"] == passed and item not in answered
                   and attempt == sequence.get(item, 0) + 1, "invalid_ask")
            if passed == "looked":
                _check(name in group and ("counted", name) in answered, "look_targets")
            asks[key], sequence[item] = current, attempt
        else:
            _check(event["event"] == "end" and key in asks and key not in ends and sequence[item] == attempt
                   and event["outcome"] in ("answered", "unread", "no_answer"), "invalid_end")
            ends[key] = event
            if event["outcome"] == "answered":
                answered.add(item)
    return asks, ends, positions, targets


def audit(out, *, run=None, ids=None, beyond=None, before=False):
    """Reconcile all attempts. Without a requested range, require the entire original roster.

    A partial range can finish on one host. It says nothing about the missing ranges on other hosts,
    the truth, or the keeper's separate review of earlier attempts and interrupted writes.
    """
    read = lambda name: records(out / (name + ".jsonl"), recovered=True)
    events = read("starts")
    _check(events and events[0].get("event") == "run", "missing_log")
    roster = events[0]["ids"]
    _check(isinstance(roster, list) and roster and (ids is None or roster == ids), "wrong_roster")
    unique([{"id": name} for name in roster])
    setting = _setting(run or events[0]["run"])
    kind = setting["kind"]
    _check(kind in ("import-party", "number") and setting["held_out"] is True and setting["timeout"] == DECISION_SECONDS
           and setting["start"] in ("cpu", "vulkan") and setting["development_device"] is None
           and setting["development_split"] is False and setting["no_repack"] is setting["first_only"]
           and all(setting[key] for key in ("program", "question", "weights", "review", "form"))
           and len(setting["set"]) == 2 and all(setting["set"]), "invalid_setting")
    asks, ends, positions, targets = _history(events, setting, roster)
    main = "first" if setting["first_only"] else "counted"
    given, reviewed, looked = (unique(read(name)) for name in ("first" if main == "first" else "answers", "reviewed", "looked"))
    _check(not (read("answers") if main == "first" else read("first")), "mixed_passes")
    details, failures, any_yes = {}, {}, set()
    for filename, passed in (("details", "counted"), ("first", "first"), ("looked-details", "looked"),
                             ("failed-details", main), ("failed", main)):
        for row in read(filename):
            key = passed, row["id"], row["attempt"]
            _check(valid_id(key[1]) and key in asks and type(key[2]) is int, "orphan_record")
            if filename == "failed":
                _check(key not in failures, "duplicate_failure")
                failures[key] = row
                continue
            _check(row["run"] == asks[key] and row["number"] == positions[key[1]], "detail_mismatch")
            slot = key, filename == "failed-details"
            _check(slot not in details, "duplicate_detail")
            details[slot] = row
            if passed == "looked" and look_yes(row, setting["start"]):
                any_yes.add(row["id"])
    finished = {"first": set(), "counted": set(), "looked": set()}
    profile = None
    for key, end in ends.items():
        passed, name, attempt = key
        done = end["outcome"] == "answered"
        failed = not done and passed != "looked"
        detail = details[key, failed]
        _check((key in failures) == failed, "failure_mismatch")
        if failed:
            _check((failures[key].get("code") or failures[key]["error"]) == end["code"], "failure_mismatch")
        if passed != "first":
            _check(detail["answer"] == end["answer"] and detail["review"] == end["review"]
                   and detail["unread"] == end["unread"], "attempt_mismatch")
            _answer(end["answer"], kind)
            _answer(end["review"], kind)
        if passed == "looked":
            _check(detail["outcome"] == end["outcome"] and detail["reason"] == end["code"], "look_mismatch")
        if not done:
            continue
        finished[passed].add(name)
        # Worker counts and the physical adapter are intentionally not part of a calibration.
        observed = {key: detail["start"].get(key) for key in (
            "build", "first_parameters_sha256", "parameters_sha256", "offload_layers", "answers_differ")}
        if profile is None:
            profile = observed
        _check(observed == profile, "runtime_changed")
        if passed != "first":
            _check(detail["start"].get("backend") == setting["start"], "another_start")
        if passed == "counted":
            _check(detail.get("start_as_expected") is True and end["answer"] == _plain(given[name])
                   and end["review"] == _plain(reviewed.get(name)), "answer_mismatch")
            _proof(detail, end["answer"], end["review"], kind)
        if passed == "looked":
            _check(name in given and detail["reason"] == end["code"] == looked[name]["reason"]
                   and detail["yes"] is looked[name]["yes"] and end["code"] != "answer_differs"
                   and looked[name].get("any_yes", False) is (name in any_yes), "look_mismatch")
    _check(set(given) == finished[main] and set(reviewed) <= finished["counted"]
           and set(looked) == finished["looked"], "unlogged_answer")
    for dropped in read("dropped"):
        _check(any(key[0:2] == ("counted", dropped["id"]) and key not in ends and not failed
                   and row["review"] == _plain(dropped) for (key, failed), row in details.items()), "dropped_mismatch")
    first, last = run["range"] if run else (1, len(roster))
    wanted = set(roster[first - 1:last])
    if (not before or beyond is not None) and not wanted <= given.keys():
        raise Ineligible("missing_answer", [name for name in roster if name in wanted and name not in given])
    if beyond is not None:
        _check((wanted & looked.keys()) <= beyond, "extra_look")
    required = targets if run is None else beyond or set()
    if not before and not required <= looked.keys():
        raise Ineligible("missing_look", [name for name in roster if name in required and name not in looked])
