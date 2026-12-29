"""Which complete external numbers a row writes (trace path one): one function for question, tools and check."""
from types import SimpleNamespace

from app.services.decisions import counterparty_numbers as numbers

def _all(_column):
    return True


def test_a_number_in_free_text_is_found_by_its_place_in_the_original_text():
    text = "代付 6222-0200-1122-3344 张三"
    [found] = numbers.numbers_in([(5, text)], _all, frozenset())
    assert (found.column, text[found.start:found.end]) == (5, "6222-0200-1122-3344")
    assert found.kind in {"account", "card"} and found.reused is False


def test_fullwidth_digits_keep_their_place_and_read_as_one_number():
    text = "转入６２２２０２００１１２２３３４４"
    [found] = numbers.numbers_in([(3, text)], _all, frozenset())
    assert text[found.start:found.end] == "６２２２０２００１１２２３３４４"


def test_amounts_dates_short_runs_and_serials_glued_to_letters_are_no_numbers():
    cells = [(1, "12345678.00"), (2, "20240105"), (3, "20240105093000"), (4, "1234567"), (5, "SN20240105123456"),
             (6, "单号123456789A"), (7, "余额 98765432.10元")]
    assert numbers.numbers_in(cells, _all, frozenset()) == ()


def _with_check(seventeen):
    weights = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
    return seventeen + "10X98765432"[sum(int(d) * w for d, w in zip(seventeen, weights)) % 11]


def test_identity_card_numbers_are_no_account_numbers():
    card = next(number for number in (_with_check("11010519410302%03d" % tail) for tail in range(100))
                if number[-1] != "X")
    old = "110105410302123"
    assert numbers.numbers_in([(1, card), (2, old), (3, "证件 " + card)], _all, frozenset()) == ()
    # Eighteen digits whose check digit or date does not hold remain a number; so do fifteen digits with a
    # valid date but no province's code.
    wrong = card[:17] + str((int(card[17]) + 1) % 10)
    cells = [(1, wrong), (2, "110105204113021230"), (3, "990105410302123")]
    assert [item.column for item in numbers.numbers_in(cells, _all, frozenset())] == [1, 2, 3]


def test_an_account_column_keeps_a_number_shaped_as_an_identity_card():
    card = next(number for number in (_with_check("11010519410302%03d" % tail) for tail in range(100))
                if number[-1] != "X")
    evidence = [{"header_row": 1, "column_index": 3, "field": "counter_account"},
                {"header_row": 1, "column_index": 5, "field": "summary"}]
    read = numbers.scanned(evidence, 1)
    found = numbers.numbers_in([(3, card), (5, "摘要 " + card)], read, frozenset())
    assert [item.column for item in found] == [3]


def test_the_own_account_and_its_spellings_are_not_external():
    own = frozenset({"6222020200112233"})
    cells = [(1, "6222 0202 0011 2233"), (2, "'6222020200112233"), (3, "对方 4000123412341234")]
    found = numbers.numbers_in(cells, _all, own)
    assert [(item.column, item.kind) for item in found] == [(3, numbers.account_keys.identifier_shape("4000123412341234"))]


def test_several_numbers_in_one_row_are_all_listed_in_column_and_text_order():
    cells = [(4, "收款 11112222333 备注 44445555666"), (2, "77778888999")]
    found = numbers.numbers_in(cells, _all, frozenset())
    assert [(item.column, item.start) for item in found] == [(4, 3), (4, 18), (2, 0)]


def test_an_area_without_any_mapping_is_not_read():
    assert numbers.scanned([], 1) is None
    assert numbers.scanned([{"header_row": 2, "column_index": 1, "field": "summary"}], 1) is None


def test_a_row_without_numbers_lists_none():
    assert numbers.numbers_in([(1, "工资"), (2, ""), (3, None)], _all, frozenset()) == ()


def test_one_number_under_two_ledgers_is_refused(monkeypatch):
    from app import db
    answers = iter([[{"self_account": "3333-0000444"}, {"self_account": "33330000444"}], [], []])
    monkeypatch.setattr(db, "q_raw", lambda *_args, **_kw: next(answers))
    try:
        numbers.ledger_key(1, "33330000444")
    except ValueError as error:
        assert str(error) == "number_ambiguous"
    else:
        raise AssertionError("two ledgers under one number must be refused")


def test_a_reused_number_stays_listed_and_marked():
    [found] = numbers.numbers_in([(1, "11112222333")], _all, frozenset(), lambda key: key == "11112222333")
    assert found.reused is True


def test_only_other_end_free_text_and_unmapped_columns_are_read():
    evidence = [{"header_row": 1, "column_index": 1, "field": "trade_no"},
                {"header_row": 1, "column_index": 2, "field": "summary"},
                {"header_row": 1, "column_index": 3, "field": "counter_account"},
                {"header_row": 1, "column_index": 4, "field": "self_account"},
                {"header_row": 2, "column_index": 5, "field": "trade_no"}]
    read = numbers.scanned(evidence, 1)
    assert [column for column in range(1, 7) if read(column)] == [2, 3, 5, 6]
    assert [read(column) for column in (2, 3, 5)] == [numbers.TEXT_COLUMN, numbers.NUMBER_COLUMN, numbers.TEXT_COLUMN]
    cells = [(1, "11112222333"), (2, "11112222444"), (4, "11112222555"), (6, "11112222666")]
    assert [item.column for item in numbers.numbers_in(cells, read, frozenset())] == [2, 6]


def test_the_other_ledger_names_us_blank_or_another(monkeypatch):
    monkeypatch.setattr(numbers, "own_numbers", lambda _case, _record, **_how: frozenset({"6222020200112233"}))
    record = SimpleNamespace(id="1")
    side = lambda written: numbers.names_us(1, record, SimpleNamespace(counterpart=written))
    assert side("6222-0202-0011-2233") == "us"
    assert side("") == "blank" and side("6222****2233") == "blank"
    assert side("4000123412341234") == "other"


# --- reading a case --------------------------------------------------------------

OURS, THEIRS, THIRD = "11110000222", "33330000444", "55550000666"


def _line(clock, own, peer, sign, amount, balance, note=""):
    names = {OURS: "合成甲", THEIRS: "合成乙", THIRD: "合成丙", "": ""}
    return [f"2041-03-02 {clock}", own, names[own], peer, names[peer], sign, f"{amount:.2f}", str(balance), "CNY",
            "", "转账", note]


def test_a_case_row_lists_the_number_its_note_writes_and_its_ledger(client, make_case, monkeypatch):
    from test_cross_source_support import register
    from test_mirror_second_review import book
    from app.services.decisions import evidence_trace

    cid = make_case("SYN counterparty numbers")
    ours = register(client, cid, book("ours.csv", [
        _line("09:00:00", OURS, THIRD, "贷", 100, 100),
        _line("10:00:00", OURS, "", "借", 43, 57, f"代付 {THEIRS[:4]}-{THEIRS[4:]} 合成乙"),
        _line("11:00:00", OURS, THIRD, "借", 1, 56, f"本方 {OURS} 自转")]))
    register(client, cid, book("theirs.csv", [
        _line("08:00:00", THEIRS, THIRD, "贷", 10, 10),
        _line("10:00:05", THEIRS, OURS, "贷", 43, 53)]))
    paid = int(ours["rows"][3]["flow_id"])
    ledger = evidence_trace.load(cid, int(ours["rows"][2]["flow_id"]))
    record = next(item for item in ledger.rows if item.id == str(paid))
    assert OURS in numbers.own_numbers(cid, record)
    [found] = numbers.external_numbers(cid, record)
    assert (found.column, found.reused) == (12, False)
    original = f"代付 {THEIRS[:4]}-{THEIRS[4:]} 合成乙"
    assert original[found.start:found.end] == f"{THEIRS[:4]}-{THEIRS[4:]}"
    assert numbers.ledger_key(cid, original[found.start:found.end]) == THEIRS
    assert numbers.ledger_key(cid, THIRD) is None
    # The own number written in a note is not external; the other end's own column is.
    own_row = next(item for item in ledger.rows if item.id == str(ours["rows"][4]["flow_id"]))
    assert [item.column for item in numbers.external_numbers(cid, own_row)] == [4]
    # Without the import's mapping of the area no column's use is known: the row is not read.
    from app.services import trace_review
    layout = trace_review._original_layout
    inspected = []

    def without_mapping(case_id, locator, *, layouts=None):
        document, evidence = layout(case_id, locator, layouts=layouts)
        inspected.append((case_id, bool(evidence)))
        return document, []

    monkeypatch.setattr(trace_review, "_original_layout", without_mapping)
    assert numbers.external_numbers(cid, record) is None
    assert (cid, True) in inspected


def test_a_number_written_full_width_under_another_name_makes_it_reused(client, make_case):
    from test_cross_source_support import register
    from test_mirror_second_review import book

    cid = make_case("SYN counterparty reused")
    wide = "".join(chr(ord(digit) + 0xFEE0) for digit in THEIRS)
    register(client, cid, book("ours.csv", [
        _line("09:00:00", OURS, THEIRS, "贷", 100, 100),
        [*_line("10:00:00", OURS, THIRD, "借", 43, 57)[:3], wide, "合成丁", *_line("10:00:00", OURS, THIRD, "借", 43, 57)[5:]]]))
    assert numbers.reused(cid, THEIRS) is True
    assert numbers.reused(cid, THIRD) is False
    # A compatibility digit (③ reads as 3) passes the sieve too.
    register(client, cid, book("more.csv", [
        _line("10:30:00", OURS, THIRD, "借", 2, 55),
        [*_line("11:00:00", OURS, THEIRS, "借", 1, 56)[:3], "⑤" + THIRD[1:], "合成戊", *_line("11:00:00", OURS, THEIRS, "借", 1, 56)[5:]]]))
    assert numbers.reused(cid, THIRD) is True


def test_decimal_is_not_a_card_group_or_a_reason_to_drop_an_adjacent_account():
    number = "6222 0000 5000 0005"
    for text in ("收款账号 " + number + " 20.01元", "20.01 " + number, number + " -20.01元", number + " 20元"):
        [found] = numbers.runs(text)
        assert text[found[0]:found[1]] == number
    for text in ("**** " + number + " 20.01元", "12345678.00", "12345678元", "20260430 20.01元"):
        assert not numbers.runs(text)


def test_compound_amounts_preserve_the_complete_physical_account_span():
    account = "６２２２　００００　５０００　０００５"
    for amount in ("20元01分", "２０元０角１分", "20 元 01 分", "20元01分转出",
                   "20元零1分", "２０圆〇壹分", "20元壹角零伍分", "20元整", "20 元转入"):
        for text in (f"汇给 {account} {amount}", f"{amount} {account}"):
            assert [(text[left:right], key) for left, right, _, key in numbers.runs(text)] == [
                (account, "6222000050000005")]


def test_a_word_starting_with_a_currency_unit_does_not_erase_the_preceding_account():
    for number in ("6222000050000005", "6222000050000005123", "6222 0000 5000 0005 123"):
        for text in (number + " 分红", number + " 元旦转入"):
            assert [key for _, _, _, key in numbers.runs(text)] == [number.replace(" ", "")]


def test_joined_amount_veto_covers_both_written_roles_but_not_a_stated_balance():
    value = "622200005000000520.01元"
    for prefix in ("转 账 给 ", "转至：", "汇给", "来自 ", "转自", "付款人", "收款方卡号："):
        assert numbers.ambiguous_amount(prefix + value, account_column=False)
    assert not numbers.ambiguous_amount("余额 " + value, account_column=False)


def test_the_last_group_is_not_a_separate_amount_or_a_complete_number_prefix():
    from app.services.decisions import evidence_trace

    for value in ("6222 0000 1000 000120.01元", "06222 0000 1000 000120元01分",
                  "6222 0000 1000 000120元零1分", "6222 0000 1000 000120元零壹分转出",
                  "06222 0000 1000 000120 元转入",
                  "６２２２　００００　１０００　１２３４２０．０１元", "6222-0000-1000-12342001分",
                  "6222 00001000000120.01元"):
        assert numbers.ambiguous_amount(value, account_column=True)
        assert numbers.ambiguous_amount("汇给：" + value, account_column=False)
        assert not numbers.runs(value)
        assert not evidence_trace._contains(value, "622200001000")
        assert not evidence_trace._contains(value, "622200001000000120")
    separate = "余额 20.01元，汇给：6222 0000 1000 0001 20.01元"
    assert not numbers.ambiguous_amount(separate, account_column=False)
    [(left, right, _, key)] = numbers.runs(separate)
    assert separate[left:right] == "6222 0000 1000 0001" and key == "6222000010000001"
    assert evidence_trace._contains(separate, key)


def test_a_possible_alias_inside_an_amount_cannot_be_refuted_even_with_irregular_groups(monkeypatch):
    own = {"9999000011112222", "6222000010000001", "6222000030000003123"}
    monkeypatch.setattr(numbers, "own_numbers", lambda *_args: own)
    for alias in own:
        for start in range(1, len(alias)):
            for pad in ("", "0"):
                for separator in (" ", " -", "　－"):
                    written = pad + alias[:start] + separator + alias[start:] + "20.01元"
                    assert not numbers.excludes_own(written, own)
                    assert numbers.names_us(1, None, SimpleNamespace(counterpart=written)) == "blank"
    assert numbers.excludes_own("6222 0000 2000 0002 20.01元", own)


def test_the_projection_alone_cannot_refute_the_original_grouped_payer(monkeypatch):
    from app.services.decisions import evidence_pair

    payer = "6222 0000 1000 000120.01元"
    ends = tuple(payer if field == "raw_payer_account" else "" for field in evidence_pair._ENDS)
    monkeypatch.setattr(numbers, "own_numbers", lambda *_args: {"6222000010000001"})
    mirror = SimpleNamespace(counterpart="6222000020000002", way="in", ends=ends)
    assert numbers.names_us(1, None, mirror) == "blank"


def test_only_a_complete_independent_number_can_rule_out_a_shorter_alias(monkeypatch):
    alias = "6222000010000001"
    own = {"9999000011112222", alias}
    monkeypatch.setattr(numbers, "own_numbers", lambda *_args: own)
    for group in ("6222 0000 1000 0001", "０６２２２－００００－１０００－０００１", alias):
        # A bare longer identifier can share digits with a known alias.
        longer = group + "20"
        assert numbers.excludes_own(longer, own)
        assert numbers.names_us(1, None, SimpleNamespace(counterpart=longer)) == "other"
        declared = "付款账号：" + longer
        for suffix in ("，20.01元", "，金额：", "，元01分", "，摘要：20.01元", "，20元01分", "，金额=元分"):
            assert not numbers.excludes_own(declared + suffix, own)
            assert not numbers.numbers_in([(1, declared + suffix)], _all, own)
        for label in ("付款账号：", "付款账号="):
            for suffix in ("", "，金额：20.01元", "；交易金额=20.01", " 金额：20.01元", "，金额=20元01分"):
                value = label + longer + suffix
                [found] = numbers.numbers_in([(1, value)], _all, own)
                assert value[found.start:found.end] == longer and numbers.excludes_own(value, own)
                assert not numbers.excludes_own("非" + value, own)
        for value in (longer + "块零1分", longer + "块", "1.01 " + longer + "块", longer + "（元）01分"):
            assert not numbers.excludes_own(value, own)
            assert numbers.names_us(1, None, SimpleNamespace(counterpart=value)) == "blank"
            assert not numbers.numbers_in([(1, value)], _all, own)
    assert numbers.excludes_own("6222 0000 2000 0002 20块零1分", own)
