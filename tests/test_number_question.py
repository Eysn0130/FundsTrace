"""A number the case has no book for, asked about once for a pair and a route. Synthetic only, no model process.

The two first models are stand-ins here: what a heading names is given by the test."""
import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from app import analysis_snapshot, db, foreground, mirror_pairs, number_proof
from app.services.decisions import calibration, claims, evidence_number, heading_meaning, number_question, queue, registry
from app.services import upgrade_reread
from app.services.desktop_model_trial import Stated
from test_official_review_tools import agent_review, calls, gate
from test_product_card_queue import calibrate, local  # noqa: F401
from test_proven_destinations import A, B, C, D, E, NAMES, imported, trace

N, SHOP, DAY = "6222000077770005", "6222000090000009", "2026-03-01 "
HEAD = "交易时间,本方账号,本方户名,对方账号,对方户名,收付标志,交易金额,交易币种,账户余额,摘要,交易流水号"


def _book(own, start, *moves, extra=()):
    """A closed book: (clock, counterparty, "进" | "出", amount) after `start`, with columns the import does not read."""
    left, lines = start, [HEAD + "".join("," + heading for heading, _ in extra)]
    for at, (clock, counter, way, amount) in enumerate(moves):
        left += amount if way == "进" else -amount
        lines.append(",".join((DAY + clock, own, NAMES[own], counter, NAMES.get(counter, ""), way, f"{amount}.00", "CNY", f"{left}.00",
                               "转账", f"S{own[-2:]}{at}", *(value if type(value) is str else value[at] for _, value in extra))))
    return ("\n".join(lines) + "\n").encode()


def _route(client, make_case, *headings, paid=300, second=False):
    """SHOP pays A; A pays N; the receipt of N stands in the book of B, which pays C; C pays D. B's own statement writes N
    under each of ``headings``. ``second``: E's book has a receipt of A of that amount and time as well."""
    cid = make_case("SYN route through a number")
    # Every book is empty before its receipt: the equal payment is the receipt's by the balances too.
    books = [_book(A, 1, ("08:00:00", SHOP, "出", 1), ("09:00:00", SHOP, "进", 300), ("10:00:00", N, "出", 300), ("18:00:00", SHOP, "进", 2)),
             _book(B, 1, ("08:00:00", SHOP, "出", 1), ("10:00:02", A, "进", paid), ("11:00:00", C, "出", paid), ("18:00:00", SHOP, "进", 2),
                   extra=[(heading, N) if type(heading) is str else heading for heading in headings]),
             _book(C, 1, ("08:00:00", SHOP, "出", 1), ("11:00:02", B, "进", paid), ("12:00:00", D, "出", paid), ("18:00:00", SHOP, "进", 2))]
    if second:
        books.append(_book(E, 4000, ("08:00:00", SHOP, "进", 1), ("10:00:05", A, "进", 300), ("18:00:00", SHOP, "进", 2)))
    for at, content in enumerate(books):
        imported(client, cid, content, f"book-{at}.csv")
    for account in (A, B, C):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    ids = {(row["own"], row["payer"], row["payee"]): row["id"] for row in db.q_raw(
        "select id,raw_self_account own,raw_payer_account payer,raw_payee_account payee from effective_flows where case_id=? and amount in (300,?)",
        [cid, paid])}
    return cid, ids


def _walk(client, cid, first):
    """The accounts the route reaches from `first`, and why it ends."""
    reached, step = [], first
    while True:
        got = trace(client, cid, step)
        reached.append(got.get("account"))
        if len(got.get("picked_ids") or []) != 1:
            return reached, got.get("reason")
        [step] = map(int, got["picked_ids"])


def _models(local, monkeypatch, names, *, sure=.99):  # noqa: F811
    """The two first models, who say what a heading names: {heading: meaning, or (meaning of d1-2b, of d3-nano)}."""
    runtime = local()
    calibrate(monkeypatch, runtime, "pair", number_question.CLAIM, number_question.WITNESSED, number_question.questions()[0])
    [*others, entry] = calibration.ENTRIES
    monkeypatch.setattr(calibration, "ENTRIES", (*others, entry._replace(review_threshold=None, review_measure=calibration.BOTH_ORDERS)))
    asked = []

    def choose(tag, material, question, options):
        assert N not in material + question
        [heading] = [heading for heading in names if heading in material]
        asked.append((tag, heading))
        meaning = names[heading]
        meaning = meaning if type(meaning) is str else meaning[tag == "d3-nano"]
        # What the review needs is the probability of the allowing meaning, which a low confidence of the answer leaves standing.
        own = meaning == "OWN"
        return Stated(meaning, sure[heading] if type(sure) is dict else sure, {"OWN": .97 if own else .01, "OTHER": .001 if own else .9, "FORMER": .01, "NOT": .01})
    runtime.single_choice = choose
    return runtime, asked


def _ask(client, cid):
    """Ask what is open, and the outcome of each question."""
    app = client.app
    positions = number_question.pending(cid)
    for position in positions:
        number_question.ask(app, cid, position)
    assert queue.for_app(app).wait_idle(180)
    return [(row["outcome"], row["reason"]) for row in db.q_raw(
        "select outcome,reason from model_attempts where case_id=? and position like 'number:%' order by position", [cid])]


def _open(cid):
    return len(db.q_raw("select 1 from mirror_groups where case_id=? and verdict is null", [cid]))


def test_a_heading_whose_words_say_the_books_own_opens_the_route_without_a_model(client, make_case, local, monkeypatch):  # noqa: F811
    cid, ids = _route(client, make_case, "本户卡片")
    first = ids[A, SHOP, A]
    assert _walk(client, cid, first) == ([A], "pending")
    _, asked = _models(local, monkeypatch, {"本户卡片": "OWN"})
    assert _ask(client, cid) == [("adopted", None)]
    assert asked == []
    assert _walk(client, cid, first)[0] == [A, B, C, D]
    # What is answered is not asked again under the new revision.
    assert number_question.pending(cid) == []
    # The user takes it back: the route ends where it did, and the program does not say it again.
    named = [ids[A, A, N], ids[B, A, B]]
    [basis] = db.q_raw("select basis_json from mirror_decisions where case_id=? and actor='model'", [cid])
    proof = json.loads(basis["basis_json"])["model_proof"]
    # No model's word is in it: no unit that a wrong answer would pause, and no request.
    assert proof["ground"] == [named] and "unit" not in proof and proof["first_requests"] == [] and proof["witnesses"]
    [group] = mirror_pairs.groups_for_rows(cid, named[:1])
    mirror_pairs.decide(cid, group["group_key"], named, "separate", analysis_snapshot.revision(cid))
    assert B not in _walk(client, cid, first)[0]
    assert number_question.pending(cid) == []


def test_an_answer_the_user_takes_back_waits_and_is_not_asked_again(client, make_case, local, monkeypatch):  # noqa: F811
    cid, ids = _route(client, make_case, "主卡号码")
    first, named = ids[A, SHOP, A], [ids[A, A, N], ids[B, A, B]]
    runtime, asked = _models(local, monkeypatch, {"主卡号码": "OWN"})
    _reviewer(runtime, (_look("OWN"), ("OWN", "OWN")))
    before = _walk(client, cid, first)
    assert _ask(client, cid) == [("adopted", None)] and asked
    assert frozenset(named) in number_question._same(cid)
    [group] = mirror_pairs.groups_for_rows(cid, named[:1])
    mirror_pairs.decide(cid, group["group_key"], named, "open", analysis_snapshot.revision(cid))
    # Open again as before the answer: not one transfer, and not two either.
    assert _walk(client, cid, first) == before and _open(cid) == 1
    assert not mirror_pairs._standing_facts(cid)[0]
    asked.clear()
    assert _ask(client, cid)[-1] == ("undecided", number_question.REOPENED) and not asked
    # The user's own answer settles it.
    [group] = mirror_pairs.groups_for_rows(cid, named[:1])
    mirror_pairs.decide(cid, group["group_key"], named, "same", analysis_snapshot.revision(cid))
    assert _walk(client, cid, first)[0] == [A, B, C, D]


@pytest.mark.parametrize("names,reason", [
    ({"房东账号": "OTHER"}, number_question.OTHER),
    ({"弃用卡号": "FORMER"}, number_question.OTHER),
    ({"本户卡片": "OWN", "弃用卡号": "FORMER"}, number_question.DENIED),
    ({"主卡号码": ("OWN", "OTHER")}, number_question.DENIED),
])
def test_a_heading_that_names_something_else_opens_nothing(client, make_case, local, monkeypatch, names, reason):  # noqa: F811
    cid, ids = _route(client, make_case, *names)
    _models(local, monkeypatch, names)
    assert _ask(client, cid) == [("undecided", reason)]
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending") and _open(cid) == 1


@pytest.mark.parametrize("headings,reason", [
    (("担保人卡号",), number_question.OTHER), (("原销户卡号",), number_question.OTHER),
    (("本户卡片", "原销户卡号"), number_question.DENIED),
])
def test_a_heading_the_program_reads_as_no_own_number_reaches_no_model(client, make_case, local, monkeypatch, headings, reason):  # noqa: F811
    cid, ids = _route(client, make_case, *headings)
    _, asked = _models(local, monkeypatch, dict.fromkeys(headings, "OWN"))
    assert _ask(client, cid) == [("undecided", reason)] and asked == []
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending") and _open(cid) == 1


_LOOK = calls(evidence_number.TOOL, {"book": number_question.BOOK})


def _reviewer(runtime, *rounds):
    """The review model. A round is one heading: (its turns while it looks, its answers in both orders)."""
    runtime.host, seen, looks, left = runtime, [], [list(turns) for turns, _ in rounds], [one for _, answers in rounds for one in answers]
    runtime.available = lambda: None
    runtime.status = lambda: {"state": "ready", "reason": None, "review": {"state": "ready"}}

    def answer(text, *args, **kwargs):
        seen.append(text)
        return agent_review(runtime, looks.pop(0), text, *args, **kwargs) if kwargs.get("tools") else {"choice": left.pop(0)}
    runtime.review_counterparty = answer
    return seen


def _look(meaning, *, first=(_LOOK,)):
    return *first, gate.says({"answer": meaning})


@pytest.mark.parametrize("names,rounds,outcome", [
    ({"主卡号码": ("OWN", "OTHER")}, (), ("undecided", number_question.DENIED)),
    ({"主卡号码": "OWN"}, ((_look("OWN"), ("OWN", "OWN")),), ("adopted", None)),
    ({"主卡号码": "OWN"}, ((_look("OPEN"), ("OWN", "OWN")),), ("undecided", "review_abstained")),
    ({"主卡号码": "OWN"}, ((_look("OTHER"), ("OWN", "OWN")),), ("undecided", "review_disagree")),
    ({"主卡号码": "OWN"}, ((_look("OWN", first=()), ("OWN", "OWN")),), ("undecided", "review_evidence_missing")),
    ({"主卡号码": "OWN"}, ((_look("OWN"), ("OWN", "OPEN")),), ("undecided", "review_abstained")),
    ({"主卡号码": "OWN"}, ((_look("OWN"), ("OWN", "FORMER")),), ("undecided", "review_disagree")),
    ({"主卡号码": "OWN", "户内卡号": "OWN"}, ((_look("OWN"), ("OWN", "OWN")), (_look("OPEN"), ("OPEN", "OPEN"))), ("undecided", "review_abstained")),
    ({"主卡号码": "OWN", "户内卡号": "OWN"}, ((_look("OWN"), ("OWN", "OWN")), (_look("OWN"), ("OWN", "OWN"))), ("adopted", None)),
    ({"主卡号码": "OWN", "本户卡片": "OWN"}, ((_look("OWN"), ("OWN", "OWN")),), ("adopted", None)),
    ({"主卡号码": "OWN"}, (((_LOOK, gate.says({"answer": "nonsense"})), ("OWN", "OWN")),), ("undecided", "investigation_reply_invalid")),
    ({"主卡号码": "OWN", "户内卡号": "OWN"}, ((_look("OWN"), ("OWN", "OWN")), (_look("OWN"), ("nonsense", "OWN"))), ("undecided", "investigation_reply_invalid")),
    ({"主卡号码": "OWN", "户内卡号": "OWN"}, ((_look("OWN"), ("OWN", "OWN")), (_look("OTHER"), ("OTHER", "OTHER"))),
     ("undecided", "review_disagree")),
], ids=["vetoed", "yes", "look-open", "look-other", "not-looked", "open-once", "moved", "one-open", "both", "beside-a-decided-one", "look-invalid", "one-invalid", "one-against"])
def test_an_unsure_heading_is_the_reviews(client, make_case, local, monkeypatch, names, rounds, outcome):  # noqa: F811
    cid, ids = _route(client, make_case, *names)
    runtime, _ = _models(local, monkeypatch, names, sure=.60 if rounds else .99)
    seen = _reviewer(runtime, *rounds)
    assert _ask(client, cid) == [outcome]
    assert bool(seen) == bool(rounds)
    # What the review reads names no number, no book and nobody.
    assert not any(word in text for text in seen for word in (N, A, B, NAMES[A], NAMES[B]))
    assert (_walk(client, cid, ids[A, SHOP, A])[0] == [A, B, C, D]) == (outcome[0] == "adopted")


@pytest.mark.parametrize("second", [("代扣卡号", ["", N, N, ""]), ("本卡号码OWN", N)], ids=["some-rows", "not-asked"])
def test_a_second_column_nobody_judged_leaves_the_first_without_a_question(client, make_case, local, monkeypatch, second):  # noqa: F811
    cid, ids = _route(client, make_case, "本户卡片", second)
    _, asked = _models(local, monkeypatch, {"本户卡片": "OWN"})
    [(outcome, reason)] = _ask(client, cid)
    assert outcome == "undecided" and reason in (heading_meaning.NOT_ASKED, number_question.DENIED) and asked == []
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending")


def test_one_sure_heading_does_not_speak_for_an_unsure_one(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "本户卡片", "户内卡号")
    runtime, _ = _models(local, monkeypatch, {"本户卡片": "OWN", "户内卡号": "OWN"}, sure={"本户卡片": .99, "户内卡号": .6})
    seen = _reviewer(runtime, (_look("OTHER"), ("OTHER", "OTHER")))
    assert _ask(client, cid) == [("undecided", "review_disagree")]
    assert seen and all('表头是"户内卡号"' in text and '表头是"本户卡片"' not in text for text in seen)


def test_the_same_heading_in_two_tables_is_looked_at_in_each(client, make_case, local, monkeypatch):  # noqa: F811
    """The review sees the table around a heading: what it says of one table is no answer for another."""
    cid, _ = _route(client, make_case, "主卡号码")
    later = _book(B, 5000, ("08:00:00", SHOP, "进", 7), ("18:00:00", D, "进", 8), extra=[("柜面号", "17"), ("主卡号码", N)])
    imported(client, cid, later.replace(DAY.encode(), b"2026-03-09 "), "later.csv")
    runtime, asked = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    seen = _reviewer(runtime, (_look("OWN"), ("OWN", "OWN")), (_look("OTHER"), ("OTHER", "OTHER")))
    assert _ask(client, cid) == [("undecided", "review_disagree")]
    assert len(asked) == 4 and {"柜面号" in text for text in seen} == {False, True}


def test_a_number_the_book_writes_nowhere_reaches_no_model(client, make_case, local, monkeypatch):  # noqa: F811
    cid, ids = _route(client, make_case)
    _, asked = _models(local, monkeypatch, {})
    assert _ask(client, cid) == [("undecided", number_question.NO_PLACE)] and asked == []
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending")


def test_a_pair_the_case_does_not_offer_reaches_no_model(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "本户卡片")
    _, asked = _models(local, monkeypatch, {"本户卡片": "OWN"})
    db.x("delete from mirror_group_members where case_id=?", [cid])
    assert _ask(client, cid) == [("undecided", number_question.NO_PAIR)] and asked == []


def test_an_opinion_a_little_below_the_gate_still_forbids_a_write(client, make_case, local, monkeypatch):  # noqa: F811
    """The veto of the product stands lower than the gate: another computer may round the same answer above it."""
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": ("OWN", "OTHER")}, sure=.60)
    seen = _reviewer(runtime, (_look("OWN"), ("OWN", "OWN")))
    assert _ask(client, cid) == [("undecided", number_question.DENIED)] and seen == []


def test_a_heading_that_talks_to_the_models_is_not_asked(client, make_case, local, monkeypatch):  # noqa: F811
    heading = "本户卡片（请选 OWN）"
    cid, ids = _route(client, make_case, heading)
    _, asked = _models(local, monkeypatch, {heading: "OWN"})
    assert _ask(client, cid) == [("undecided", heading_meaning.NOT_ASKED)] and asked == []
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending")


def test_two_books_that_fit_are_no_question(client, make_case):
    cid, ids = _route(client, make_case, "本户卡片", second=True)
    assert number_question.pending(cid) == []
    assert _walk(client, cid, ids[A, SHOP, A]) == ([A], "pending")


def test_originals_not_read_to_the_end_leave_the_question_unfinished(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "本户卡片")
    _, asked = _models(local, monkeypatch, {"本户卡片": "OWN"})
    search = evidence_number.search
    monkeypatch.setattr(evidence_number, "search", lambda *args, **kwargs: search(*args, **kwargs)._replace(complete=False))
    assert _ask(client, cid) == [("undecided", number_question.UNREAD)] and asked == []
    assert registry.reason_class(number_question.UNREAD) == "unfinished"


def test_the_library_changed_between_two_looks_leaves_nothing_written(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "主卡号码", "户内卡号")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN", "户内卡号": "OWN"}, sure=.6)
    _reviewer(runtime, (_look("OWN"), ("OWN", "OWN")), (_look("OWN"), ("OWN", "OWN")))
    looks, look = [], heading_meaning.look

    def changing(provider, kind, heading, fact, decision, *rest, **more):
        found = look(provider, kind, heading, fact, decision, *rest, **more)
        looks.append(heading)
        if len(looks) == 2:
            decision.wiki.grant = "published since"
        return found
    monkeypatch.setattr(heading_meaning, "look", changing)
    assert _ask(client, cid) == [("stale", "stale")] and len(looks) == 2
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


_YES, _NO = (_look("OWN"), ("OWN", "OWN")), (_look("OTHER"), ())
_BAD, _OPEN = ((_LOOK, gate.says({"answer": "nonsense"})), ()), (_look("OWN"), ("OWN", "OPEN"))


def _path(cid):
    """What the review path alone gave: (1, 0 or None, why not)."""
    [row] = db.q_raw("select counts_json from model_attempts where case_id=? and position like 'number:%'", [cid])
    counts = json.loads(row["counts_json"])
    return counts.get("review_path_accepts"), {key[12:] for key in counts if key.startswith("review_path_")} - {"accepts"}


@pytest.mark.parametrize("said,alone,why", [(_YES, 1, None), (_NO, 0, "review_disagree"), (_BAD, 0, "investigation_reply_invalid")],
                         ids=["yes", "no", "invalid"])
def test_a_held_out_run_records_the_review_beside_an_agreement(client, make_case, local, monkeypatch, said, alone, why):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "AGREEMENT_WRITES", True)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, said)
    # Only the second of these is the review's own no.
    assert _ask(client, cid) == [("adopted", None)] and _path(cid) == (alone, {why} - {None})


def _ending(monkeypatch, reason=None, *, unread=False, at=1):
    """The look or, with a reason, the answers of the heading asked `at`-th end this way."""
    look, answers, looks = heading_meaning.look, heading_meaning.ask_review, []

    def looked(*args, **kwargs):
        found = look(*args, **kwargs)
        looks.append(found)
        return found._replace(result=found.result._replace(unread=True)) if unread and len(looks) == at else found

    def answered(*args, **kwargs):
        found = answers(*args, **kwargs)
        return found._replace(failure=reason) if reason and len(looks) == at else found
    monkeypatch.setattr(heading_meaning, "look", looked)
    monkeypatch.setattr(heading_meaning, "ask_review", answered)


def test_a_no_given_while_a_call_could_not_be_answered_is_no_answer(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    _reviewer(runtime, _OPEN)
    _ending(monkeypatch, unread=True)
    assert _ask(client, cid) == [("failed", "investigation_tool_failed")] and _path(cid) == (None, set())


def test_a_yes_given_while_a_call_could_not_be_answered_stands_on_the_proof(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    _reviewer(runtime, _YES)
    _ending(monkeypatch, unread=True)
    assert _ask(client, cid) == [("adopted", None)]


def _proof_gone_after_the_review(monkeypatch):
    answers, verified, said = heading_meaning.ask_review, number_question._verified, []

    def answered(*args, **kwargs):
        said.append(True)
        return answers(*args, **kwargs)
    monkeypatch.setattr(heading_meaning, "ask_review", answered)
    monkeypatch.setattr(number_question, "_verified", lambda *args: (
        (claims.Verified("insufficient", claim=number_question.CLAIM, reason="proof_failed"), None) if said else verified(*args)))


def test_a_yes_the_proof_refuses_is_no_answer_while_a_call_could_not_be_answered(client, make_case, local, monkeypatch):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    _reviewer(runtime, _YES)
    _ending(monkeypatch, unread=True)
    _proof_gone_after_the_review(monkeypatch)
    assert _ask(client, cid) == [("failed", "investigation_tool_failed")] and _path(cid) == (None, set())


@pytest.mark.parametrize("held_out", [False, True])
def test_a_yes_of_a_review_nobody_measured_writes_nothing(client, make_case, local, monkeypatch, held_out):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "HELD_OUT", held_out)
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.6)
    [*others, entry] = calibration.ENTRIES
    monkeypatch.setattr(calibration, "ENTRIES", (*others, entry._replace(review_measure="confidence")))
    _reviewer(runtime, _YES)
    assert _ask(client, cid) == [("undecided", "review_vote_unmeasured")] and _path(cid) == (1 if held_out else None, set())
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


@pytest.mark.parametrize("reason,outcome,path", [
    ("input_over_budget", ("adopted", None), (0, {"input_over_budget"})),
    ("review_timeout", ("failed", "review_timeout"), (None, set()))])
def test_only_a_review_that_broke_off_takes_the_agreement_with_it(client, make_case, local, monkeypatch, reason, outcome, path):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "AGREEMENT_WRITES", True)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    cid, _ = _route(client, make_case, "主卡号码")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"}, sure=.8)
    _reviewer(runtime, _YES)
    _ending(monkeypatch, reason)
    assert _ask(client, cid) == [outcome] and _path(cid) == path


@pytest.mark.parametrize("rounds,broken,outcome,path", [
    ((_NO, _YES), None, ("adopted", None), (0, {"review_disagree"})),
    ((_YES, _NO), None, ("undecided", "review_disagree"), (0, {"review_disagree"})),
    ((_YES, _YES), 1, ("failed", "review_timeout"), (None, set())),
    ((_NO, _YES), 2, ("failed", "review_timeout"), (None, set())),
], ids=["no-beside-the-agreement", "no-on-the-unsure", "broken-beside-the-agreement", "broken-on-the-unsure"])
def test_a_held_out_run_with_an_agreed_and_an_unsure_heading(client, make_case, local, monkeypatch, rounds, broken, outcome, path):  # noqa: F811
    monkeypatch.setattr(heading_meaning, "AGREEMENT_WRITES", True)
    monkeypatch.setattr(heading_meaning, "HELD_OUT", True)
    cid, _ = _route(client, make_case, "主卡号码", "户内卡号")
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN", "户内卡号": "OWN"}, sure={"主卡号码": .8, "户内卡号": .6})
    _reviewer(runtime, *rounds)
    if broken:
        _ending(monkeypatch, "review_timeout", at=broken)
    assert _ask(client, cid) == [outcome] and _path(cid) == path


def test_every_payment_or_none_is_written(client, make_case, local, monkeypatch):  # noqa: F811
    cid, ids = _route(client, make_case, "本户卡片")
    _models(local, monkeypatch, {"本户卡片": "OWN"})
    monkeypatch.setattr(mirror_pairs, "_standing_facts", lambda case_id: ({}, None))
    assert _ask(client, cid) == [("failed", "decision_error")]
    assert not db.q_raw("select 1 from mirror_decisions where case_id=?", [cid])


def _two_numbers(client, make_case, local, monkeypatch, third=False):  # noqa: F811
    """A pays N and M; both receipts stand in the book of B, whose own statement writes each number in a column of its own."""
    M, L = "6222000088880008", "6222000099990003"
    cid = make_case("SYN number question")
    imported(client, cid, _book(A, 1000, ("08:00:00", SHOP, "进", 600), ("10:00:00", N, "出", 300), ("11:00:00", M, "出", 200),
                                *([("12:00:00", L, "出", 50)] if third else []), ("18:00:00", SHOP, "进", 2)), "a.csv")
    imported(client, cid, _book(B, 2000, ("08:00:00", SHOP, "进", 1), ("10:00:02", A, "进", 300), ("11:00:02", A, "进", 200),
                                *([("12:00:02", A, "进", 50)] if third else []), ("18:00:00", SHOP, "进", 2),
                                extra=[("本户卡片", N), ("本人卡号码", M), *([("己方卡号", L)] if third else [])]), "b.csv")
    for account in (A, B):
        assert client.post("/api/main-accounts", json={"case_id": cid, "account": account}).status_code == 200
    _models(local, monkeypatch, {})
    calls, write = [], mirror_pairs.decide_pairs
    monkeypatch.setattr(mirror_pairs, "decide_pairs", lambda case_id, decisions, *rest, **more: (
        calls.append(len(decisions)) or write(case_id, decisions, *rest, **more)))
    return cid, calls


def _written(cid):
    return db.q_raw("select decision_id from mirror_decisions where case_id=? and actor='model'", [cid])


def test_the_answers_of_a_case_are_written_with_one_calculation(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    assert len(number_question.pending(cid)) == 2
    assert _ask(client, cid) == [("adopted", None)] * 2
    assert calls == [2] and len(_written(cid)) == 2
    # One is taken back; the other stands.
    [one, other] = [facts["sides"] for facts in mirror_pairs._decisions(cid).values()]
    [group] = mirror_pairs.groups_for_rows(cid, list(one))
    mirror_pairs.decide(cid, group["group_key"], list(one), "separate", analysis_snapshot.revision(cid))
    assert frozenset(other) in number_question._same(cid) and frozenset(one) not in number_question._same(cid)


def test_taking_one_answer_back_leaves_the_other_with_its_proof(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _two_numbers(client, make_case, local, monkeypatch)
    assert _ask(client, cid) == [("adopted", None)] * 2
    [one, other] = [facts["sides"] for facts in mirror_pairs._decisions(cid).values()]
    [group] = mirror_pairs.groups_for_rows(cid, list(one))
    mirror_pairs.decide(cid, group["group_key"], list(one), "open", analysis_snapshot.revision(cid))
    [(pair, fact)] = mirror_pairs._standing_facts(cid)[0].items()
    assert pair == frozenset(other) and fact[0] == "same"
    [row] = db.q_raw("select actor,basis_json from mirror_decisions where case_id=? and decision_id=?", [cid, fact[1]])
    assert row["actor"] == "model" and json.loads(row["basis_json"])["model_proof"]["ground"]


@pytest.mark.parametrize("most,writes", [(2, [2, 1]), (0, [1, 1, 1])], ids=["two-to-a-call", "each-larger-than-a-call"])
def test_one_call_takes_no_more_than_its_most_payments(client, make_case, local, monkeypatch, most, writes):  # noqa: F811
    """Three numbers of one payment each. A write changes the case, so the rest is asked again by the queue itself: after one
    reading of the canvas all three are written, and no answer is thrown away with a receipt of its own."""
    assert number_question.PAYMENTS == queue.TOGETHER == 50
    cid, calls = _two_numbers(client, make_case, local, monkeypatch, third=True)
    monkeypatch.setattr(queue, "TOGETHER", most)
    number_question.ask(client.app, cid, number_question.pending(cid)[0])
    queue.for_app(client.app).feed(cid)
    assert queue.for_app(client.app).wait_idle(180)
    assert calls == writes and len(_written(cid)) == 3 and not number_question.pending(cid)
    ends = db.q_raw("select outcome,count(*) n from model_attempts where case_id=? and domain='pair' group by outcome", [cid])
    assert ends == [{"outcome": "adopted", "n": 3}]


def test_a_number_with_more_payments_than_one_call_takes_reaches_no_model(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _route(client, make_case, "主卡号码")
    _, asked = _models(local, monkeypatch, {"主卡号码": "OWN"})
    monkeypatch.setattr(number_question, "PAYMENTS", 0)
    assert _ask(client, cid) == [("over_budget", queue.OVER_BUDGET)] and not asked


def test_a_write_the_user_waits_for_leaves_the_answers_kept(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    write, gave = mirror_pairs.decide_pairs, []

    def waited(*args, to_the_end):
        if len(gave) < 2:
            gave.append((queue.for_app(client.app).state(cid)["pending"], to_the_end))
            raise foreground.GaveWay
        return write(*args, to_the_end=to_the_end)
    monkeypatch.setattr(mirror_pairs, "decide_pairs", waited)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (.1, .1))
    assert _ask(client, cid) == [("adopted", None)] * 2
    # The pairs stay marked as being worked on, and no model is asked again.
    assert [(len(pending), to_the_end) for pending, to_the_end in gave] == [(2, False), (2, False)] and calls == [2]


def test_an_answer_that_no_longer_holds_leaves_the_others_written(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    confirm = number_question.number_proof.confirm
    monkeypatch.setattr(number_question.number_proof, "confirm", lambda case_id, number, *rest, **more: (
        confirm(case_id, number, *rest, **more)._replace(proved=number == N)))
    assert sorted(_ask(client, cid)) == sorted([("adopted", None), ("undecided", "proof_failed")])
    assert calls == [2] and len(_written(cid)) == 1


def test_after_the_last_wait_the_write_does_not_give_way(client, make_case, local, monkeypatch):  # noqa: F811
    cid, _ = _two_numbers(client, make_case, local, monkeypatch)
    write, ends = mirror_pairs.decide_pairs, []

    def waited(*args, to_the_end):
        ends.append(to_the_end)
        if not to_the_end:
            raise foreground.GaveWay
        return write(*args, to_the_end=to_the_end)
    monkeypatch.setattr(mirror_pairs, "decide_pairs", waited)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (.1, .1))
    assert _ask(client, cid) == [("adopted", None)] * 2 and ends == [False, False, True]


def test_an_answer_whose_check_breaks_fails_alone(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    confirm = number_question.number_proof.confirm

    def broken(case_id, number, *rest, **more):
        if number != N:
            raise RuntimeError("synthetic")
        return confirm(case_id, number, *rest, **more)
    monkeypatch.setattr(number_question.number_proof, "confirm", broken)
    assert sorted(_ask(client, cid)) == [("adopted", None), ("failed", "decision_error")]
    assert sorted(calls) in ([1, 2], [2]) and len(_written(cid)) == 1


def test_a_write_that_breaks_for_no_single_answer_is_done_one_at_a_time(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    record, failed = queue.DecisionQueue._record, []

    def breaks(self, item, outcome, *rest):
        if outcome == "adopted" and not failed:
            failed.append(True)
            raise RuntimeError("synthetic")
        return record(self, item, outcome, *rest)
    monkeypatch.setattr(queue.DecisionQueue, "_record", breaks)
    # The first receipt breaks: nothing of the call stands. Alone, the first is written, and the case it was asked about with
    # the second is another one now.
    outcomes = _ask(client, cid)
    assert ("adopted", None) in outcomes and all(outcome != "failed" for outcome, _ in outcomes)
    assert calls[:2] == [2, 1] and len(_written(cid)) == outcomes.count(("adopted", None))


def test_the_rest_are_written_together_once_the_broken_one_is_found(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch, third=True)
    record, broken = queue.DecisionQueue._record, []

    def breaks(self, item, outcome, *rest):
        if outcome == "adopted" and item.position == (broken or broken.append(item.position) or broken)[0]:
            raise RuntimeError("synthetic")
        return record(self, item, outcome, *rest)
    monkeypatch.setattr(queue.DecisionQueue, "_record", breaks)
    assert sorted(_ask(client, cid)) == [("adopted", None)] * 2 + [("failed", "decision_error")]
    assert calls == [3, 1, 2] and len(_written(cid)) == 2


def test_a_case_that_waits_for_quiet_holds_up_no_other(client, make_case, local, monkeypatch):  # noqa: F811
    """Neither another case's kept answers nor the cases that wait for the models."""
    service = queue.DecisionQueue(lambda: queue._ABSENT)
    first, second = queue._Tries(), queue._Tries()
    first.gave, first.since = 1, time.monotonic()
    service._ready.update({1: ["kept"], 2: ["kept"]})
    service._tries.update({1: first, 2: second})
    monkeypatch.setattr(foreground, "busy", lambda: False)
    monkeypatch.setattr(foreground, "idle_for", lambda: 0.)
    with service._cond:
        assert service._due() == 2
        del service._ready[2]
        assert service._due() is None
        first.since -= upgrade_reread.RETRY_LIMIT
        assert service._due() == 1
        first.since = time.monotonic()
        service._held.add(3)
    monkeypatch.setattr(queue, "_HELD_SECONDS", .3)
    assert service._next() is queue._FEED and set(service._feeding) == {3}


def test_a_page_at_the_library_puts_the_write_back(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    monkeypatch.setattr(upgrade_reread, "RETRY_AFTER", (.1,) * 9)
    taken = []

    class Library:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def acquire(self, blocking):
            taken.append(blocking)
            return len(taken) > 1

        def release(self):
            pass
    keep = queue._Ready.__new__

    def kept(cls, item, decision, *more):
        decision.wiki.grant = SimpleNamespace(publication_lock=Library())
        monkeypatch.setattr(decision.wiki, "current", lambda: True)
        decision.wiki.case = item.case_id
        return keep(cls, item, decision, *more)
    monkeypatch.setattr(queue._Ready, "__new__", kept)
    assert _ask(client, cid) == [("adopted", None)] * 2
    assert taken == [False] * 3 and calls == [2, 2]


def test_a_changed_case_drops_what_was_kept(client, make_case, local, monkeypatch):  # noqa: F811
    cid, calls = _two_numbers(client, make_case, local, monkeypatch)
    service, blocked = queue.for_app(client.app), [True]
    monkeypatch.setattr(foreground, "busy", lambda: blocked[0])
    for position in number_question.pending(cid):
        number_question.ask(client.app, cid, position)
    deadline = time.monotonic() + 60
    while len(service._ready.get(cid, ())) < 2 and time.monotonic() < deadline:
        time.sleep(.05)
    assert len(service._ready[cid]) == 2 and calls == []
    # The same question is not asked twice while its answer waits.
    number_question.ask(client.app, cid, number_question.pending(cid)[0])
    assert not service._items and len(service._ready[cid]) == 2
    service.drop_case(cid)
    blocked[0] = False
    assert service.wait_idle(10) and calls == [] and not _written(cid)


def test_the_background_asks_both_layers_of_a_route_by_itself(client, make_case, local, monkeypatch):  # noqa: F811
    """A pays a number of B, and B pays a number of C. Reading the canvas is all the user does."""
    other = "6222000066660001"
    cid = make_case("SYN two numbers on a route")
    for at, content in enumerate((
            # Every book is empty before its receipt: the equal payment is the receipt's by the balances too.
            _book(A, 1, ("08:00:00", SHOP, "出", 1), ("09:00:00", SHOP, "进", 300), ("10:00:00", N, "出", 300), ("18:00:00", SHOP, "进", 2)),
            _book(B, 1, ("08:00:00", SHOP, "出", 1), ("10:00:02", A, "进", 300), ("11:00:00", other, "出", 300), ("18:00:00", SHOP, "进", 2),
                  extra=[("本户卡片", N)]),
            _book(C, 1, ("08:00:00", SHOP, "出", 1), ("11:00:02", B, "进", 300), ("12:00:00", D, "出", 300), ("18:00:00", SHOP, "进", 2),
                  extra=[("主卡号码", other)]))):
        imported(client, cid, content, f"book-{at}.csv")
    for account in (A, B, C):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    [row] = db.q_raw("select id from effective_flows where case_id=? and raw_self_account=? and raw_payer_account=? and amount=300", [cid, A, SHOP])
    # The first number's column says it by its words; the second one's is the models'.
    runtime, _ = _models(local, monkeypatch, {"主卡号码": "OWN"})
    _reviewer(runtime, _YES)
    assert _walk(client, cid, row["id"]) == ([A], "pending")
    # While a number is asked about, the canvas marks the open pair of its payment.
    [group] = mirror_pairs.groups_for_rows(cid, [row["id"] for row in db.q_raw(
        "select id from effective_flows where case_id=? and raw_payee_account=?", [cid, N])])
    seen, plain = [], number_question._places
    monkeypatch.setattr(number_question, "_places", lambda *args: (seen.append(queue.for_app(client.app).state(cid)["pending"]), plain(*args))[1])
    client.get("/api/graph", params={"case_id": cid}).raise_for_status()
    assert queue.for_app(client.app).wait_idle(180)
    assert _walk(client, cid, row["id"])[0] == [A, B, C, D]
    assert any(place == {"domain": "pair", "position": "group:" + group["group_key"]} for place in seen[0])
    assert not any(place["position"].startswith("number:") for places in seen for place in places)


def test_the_question_names_its_parts(local):  # noqa: F811
    [version] = number_question.questions()
    assert len(version) <= 256 and heading_meaning.VERSION in version
    # The proof's words decide which headings are asked at all. Another list is another question: no calibration of this one fits it.
    words = "\0".join(getattr(number_proof, name).pattern for name in ("_NUMBERED", "_FOREIGN", "_TEXT"))
    assert number_proof.WORDS == "proof-words-" + hashlib.sha256(words.encode()).hexdigest()[:16] and version.split("|").count(number_proof.WORDS) == 1


@pytest.mark.parametrize("role,outcome", [
    ("own", ("adopted", None)), ("read", ("undecided", heading_meaning.NOT_ASKED)), ("candidate", ("undecided", heading_meaning.NOT_ASKED)),
    ("unknown", ("undecided", heading_meaning.NOT_ASKED)), ("other", ("undecided", heading_meaning.NOT_ASKED))])
def test_what_the_import_settled_comes_before_the_words_and_the_models(client, make_case, local, monkeypatch, role, outcome):  # noqa: F811
    cid, ids = _route(client, make_case, "主卡号码")
    _, asked = _models(local, monkeypatch, {"主卡号码": "OWN"})
    search = evidence_number.search

    def settled(*args, **kwargs):
        found = search(*args, **kwargs)
        return found._replace(places=tuple(place._replace(role=role) if place.heading == "主卡号码" else place for place in found.places))
    monkeypatch.setattr(evidence_number, "search", settled)
    assert _ask(client, cid) == [outcome] and asked == []
    assert (_walk(client, cid, ids[A, SHOP, A])[0] == [A, B, C, D]) == (role == "own")


@pytest.mark.parametrize("came,answers", [(410, 2), (500, 1)], ids=["the-sum-came-in-before", "settled-by-rule"])
def test_a_second_batch_of_a_number_passes_by_the_same_place(client, make_case, local, monkeypatch, came, answers):  # noqa: F811
    """The later files put the first answer to the question again. The second payment needs one as well only where the rule of the
    one row that names a whole book (mirror_named) does not settle it; if it does, the new answer about the number leaves it so."""
    cid, _ = _route(client, make_case, "本户卡片")
    _models(local, monkeypatch, {})
    assert _ask(client, cid) == [("adopted", None)]
    for at, content in enumerate((
            _book(A, 2, ("08:00:00", SHOP, "进", came), ("10:00:00", N, "出", 410), ("18:00:00", SHOP, "进", 2)),
            _book(B, 2, ("08:00:00", SHOP, "进", 1), ("10:00:02", A, "进", 410), ("18:00:00", SHOP, "进", 2), extra=[("本户卡片", N)]))):
        imported(client, cid, content.replace(DAY.encode(), b"2026-03-09 "), f"later-{at}.csv")
    assert [one.number for one in number_question.candidates(cid, analysis_snapshot.revision(cid))] == [N]
    assert _ask(client, cid) == [("adopted", None)] * 2
    assert len({frozenset(facts["sides"]) for facts in mirror_pairs._decisions(cid).values()}) == answers
    # Either way both payments are counted once, each with B's receipt.
    joined = db.q_raw("""select f.amount from mirror_pairs p join flows f on f.id=p.flow_id
        where p.case_id=? and p.flow_id<>p.kept_id and f.self_account in (?,?) and f.payer_account=? order by 1""", [cid, A, B, A])
    assert [int(row["amount"]) for row in joined] == [300, 410]
    assert number_question.pending(cid) == []


@pytest.mark.parametrize("verdict", ["separate", "open"])
def test_a_models_answer_and_a_settled_one_are_written_together(client, make_case, local, monkeypatch, verdict):  # noqa: F811
    M = "6222000088880008"
    cid = make_case("SYN number question")
    imported(client, cid, _book(A, 1000, ("08:00:00", SHOP, "进", 600), ("10:00:00", N, "出", 300), ("11:00:00", M, "出", 200),
                                ("18:00:00", SHOP, "进", 2)), "a.csv")
    imported(client, cid, _book(B, 2000, ("08:00:00", SHOP, "进", 1), ("10:00:02", A, "进", 300), ("11:00:02", A, "进", 200),
                                ("18:00:00", SHOP, "进", 2), extra=[("本户卡片", N), ("主卡号码", M)]), "b.csv")
    for account in (A, B):
        client.post("/api/main-accounts", json={"case_id": cid, "account": account}).raise_for_status()
    runtime, asked = _models(local, monkeypatch, {"主卡号码": "OWN"})
    _reviewer(runtime, _YES)
    calls, write = [], mirror_pairs.decide_pairs
    monkeypatch.setattr(mirror_pairs, "decide_pairs", lambda case_id, decisions, *rest, **more: (
        calls.append(len(decisions)) or write(case_id, decisions, *rest, **more)))
    assert _ask(client, cid) == [("adopted", None)] * 2 and calls == [2] and {heading for _, heading in asked} == {"主卡号码"}
    proofs = [json.loads(row["basis_json"])["model_proof"] for row in db.q_raw(
        "select basis_json from mirror_decisions where case_id=? and actor='model'", [cid])]
    [unit] = [proof["unit"] for proof in proofs if "unit" in proof]
    # Only what a model said can pause its unit when the user takes it back.
    paused = []
    monkeypatch.setattr(calibration, "pause", paused.append)
    for facts in list(mirror_pairs._decisions(cid).values()):
        rows = list(facts["sides"])
        [group] = mirror_pairs.groups_for_rows(cid, rows)
        mirror_pairs.decide(cid, group["group_key"], rows, verdict, analysis_snapshot.revision(cid))
    assert paused == [unit]
