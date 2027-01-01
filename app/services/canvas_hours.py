"""Whether the hours a question names were all searched.

The model fills in the hours of a search, and may cut 晚上十点以后到凌晨一点 down to 22:00 to 23:59. One search does not show
that: the rest may come with the next. So nothing is refused. Before the answer is shown, the hours of all searches are set
against those of the question. Where some are missing, the model is sent back once to search anew, and what it finds then takes
the place of the searches that stopped short, so that rows, conditions and sums come from one reading. What was not cut short
stays. What is missing after that is named.
"""
from dataclasses import dataclass
from datetime import date

from . import canvas_dates

DAY, MONTH = 24 * 60, 28
_VIEW = {"by", "order", "limit", "original"}  # How a result is shown, not what it holds.


def _minutes(start, stop):
    """The minutes of one night: those up to midnight, and those of the day after."""
    first, last = (int(one[:2]) * 60 + int(one[3:]) for one in (start, stop))
    return (frozenset(range(first, last + 1)), frozenset()) if first <= last else (
        frozenset(range(first, DAY)), frozenset(range(last + 1)))


@dataclass(frozen=True)
class Search:
    """One search that was answered. `days` are ordinals, None where it names no day."""
    given: dict
    days: frozenset | None
    start: str | None
    stop: str | None
    books: tuple
    month: bool = False  # Of a month or more.
    when: tuple = ()  # The days as they were asked for, beyond the books too.
    block: str = ""
    most: tuple = ()  # What it wrote into `Facts.most`.
    currencies: tuple = ()  # The explicit union actually queried, separate from a single tool argument.

    @property
    def parts(self):
        return _parts(self.days, self.start or "00:00", self.stop or "23:59")

    @property
    def timed(self):
        return bool(self.start or self.stop)

    def holds(self):
        return {key: value for key, value in self.given.items() if key not in _VIEW}.items()


def search(given, books):
    """`given`: the conditions as settled, with the hours that are really searched. `books`: their first and last day."""
    days, month = None, False
    if "when" in given:
        month = any((b - a).days + 1 >= MONTH for a, b in given["when"])
        low, high = (date.fromisoformat(str(one)).toordinal() for one in books)
        # Outside the books there is nothing to miss.
        days = frozenset(day for a, b in given["when"] for day in range(max(a.toordinal(), low - 1), min(b.toordinal(), high) + 1))
    rest = {key: str(value) if key in ("over", "at_least", "under", "at_most") else value for key, value in given.items()
            if key not in ("when", "weekly", "clock_from", "clock_to", "sources")}
    return Search(rest, days, given.get("clock_from"), given.get("clock_to"), books, month, tuple(given.get("when", ())))


def _parts(days, start, stop):
    """[(days, minutes)] as the calendar has them. A night belongs to the day it begins on."""
    evening, after = _minutes(start, stop)
    return [(days, evening), *([(None if days is None else frozenset(day + 1 for day in days), after)] if after else [])]


def _missing(needed, parts, books):
    """Whether the parts leave out any of what is needed."""
    for days, minutes in needed:
        if days is None:
            if minutes - frozenset().union(*(found for on, found in parts if on is None)):
                return True
            continue
        last = date.fromisoformat(str(books[1])).toordinal() if books else max(days, default=0)
        if any(minutes - frozenset().union(*(found for on, found in parts if on is None or day in on)) for day in days if day <= last):
            return True
    return False


def _nights(one, way):
    """The days on which the nights begin that this search looked into."""
    if one.days is None:
        return None
    evening, after = _minutes(*way)
    (_, early), *late = one.parts
    if early & evening:
        return one.days
    if early & after:  # 3月6日 00:00 to 01:00 is the end of the night of the 5th.
        return frozenset(day - 1 for day in one.days)
    if late and late[0][1] & evening:
        return frozenset(day + 1 for day in one.days)
    return one.days


def _covers(searches, one, way):
    """Whether the searches under no more conditions than `one` has looked through all of the stretch, on its days."""
    return _through([other for other in searches if other.holds() <= one.holds() and (other.timed or not one.timed)], one, way)


def _through(searches, one, way):
    parts = [part for other in searches for part in other.parts]
    if not _missing(_parts(_nights(one, way), *way), parts, one.books):
        return True
    # 5月 searched before and after midnight has every hour of the month's own days, and its title says which days they are.
    # Of a single night the hours after midnight would be the wrong ones.
    return one.month and not _missing([(one.days, found) for found in _minutes(*way)], parts, one.books)


def _overlap(one, way):
    minutes = frozenset().union(*(found for _, found in one.parts))
    asked = frozenset().union(*_minutes(*way))
    return len(minutes & asked), -len(asked)


def short(facts, alone=None):
    """(the stretches of the question that no search went through whole, the searches that stopped inside one)"""
    asked = canvas_dates.hours(facts.question)
    searches, missing, cut, done = [alone] if alone else facts.searches, [], [], set()
    if asked and not searches and (facts.flows or facts.nothing):
        return [ways[0] for ways in asked], []  # Only free queries were read, whose hours are not known here.
    # One without hours says so, and holds them all unless it names a day whose night runs on. It is held to that only
    # where no search with hours went through the stretch.
    for one in sorted(searches, key=lambda one: not one.timed) if asked else ():
        near = [(at, ways) for at, ways in enumerate(asked) if any(_overlap(one, way)[0] for way in ways)]
        whole = {at for at, ways in near if any(_covers(searches, one, way) for way in ways)}
        if one.timed:
            done |= whole
        elif one.days is None:
            continue
        else:
            near = [(at, ways) for at, ways in near if at not in done | whole]
            whole = set()
        if not whole and near:
            missing += [(at, max(ways, key=lambda way: _overlap(one, way))) for at, ways in near]
            cut += [one] * one.timed
    if not alone and any(one.timed for one in searches):
        missing += [(at, ways[0]) for at, ways in enumerate(asked) if at not in done and at not in {at for at, _ in missing}]
    return list(dict.fromkeys(way for _, way in missing)), cut


def replaced(facts, cut):
    """Whether the model, sent back, searched every stretch whole, and what it had asked about before with it: the days and
    the conditions of each search that stopped short, and no other days."""
    asked, timed = canvas_dates.hours(facts.question), [one for one in facts.searches if one.timed]
    if short(facts)[0] or not all(any(_covers(facts.searches, one, way) for one in timed for way in ways) for ways in asked):
        return False
    dated = frozenset().union(*(days or () for old in cut for days in (old.days, *(_nights(old, way) for ways in asked for way in ways))))
    for old in cut:
        near = [ways for ways in asked if any(_overlap(old, way)[0] for way in ways)]
        if any(_nights(old, way) != old.days and any(other.days == old.days and other.holds() == old.holds() and _nights(other, way) == old.days
                                                     for other in cut) for ways in near for way in ways):
            continue  # 5月5日 before and after midnight: the one night was meant, and the other search stands for it.
        again = [one for one in timed if one.holds() >= old.holds() and (old.days is None or one.days is not None and one.days <= dated)]
        if not all(any(_through(again, old, way) for way in ways) for ways in near):
            return False
    return True


def fuller(facts):
    """The searches that a later one of the same conditions and days takes in, where the question names one stretch and no
    other hour: 其中零点以后几笔 asks for a part by itself."""
    if not canvas_dates.one_stretch(facts.question):
        return []
    (ways,), found = canvas_dates.hours(facts.question), []
    for at, one in enumerate(facts.searches):
        if one.timed and not any(_covers([one], one, way) for way in ways) and any(
                other.given == one.given and other.days == one.days and not _missing(one.parts, other.parts, one.books)
                and any(_covers([other], other, way) for way in ways) for other in facts.searches[at + 1:]):
            found.append(one)
    return found


def named(ways):
    return "、".join(f"{a} 至{'次日' if a > b else ''} {b}" for a, b in ways)


def fill(ways):
    return "；".join(f"clock_from 填 {a}，clock_to 填 {b}" for a, b in ways)


def ask(ways, others=()):
    """What the model is told, to search once more. `others`: conditions beside the hours (canvas_limits)."""
    names = [*(["每天 " + named(ways)] if ways else []), *(one.words for one in others)]
    fills = [*([fill(ways)] if ways else []), *(one.fill for one in others)]
    return (f"用户问的是{'、'.join(names)}，刚才没有查全或没有照填。没有查对的那几项不再使用，请从头再查一次：用 case_db_summary，"
            + "；".join(fills) + ("。每段一次查完，不要分开。when 只填日期，没说日期就不填。" if ways else "。")
            + "用户说的其他条件都要填上，问到几个人就每个人都查。")


def told(facts, alone=None):
    """What to say of the hours that are still missing. `alone`: a search that goes into a file, held to the stretches it
    looked into. Another part may have the rest."""
    ways, _ = short(facts, alone)
    return f"问到的每天 {named(ways)} 没有确认查全，以上结果可能不全。" if ways else ""
