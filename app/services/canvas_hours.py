"""Whether the hours a question names were all searched.

The model fills in the hours of a search, and may cut 晚上十点以后到凌晨一点 down to 22:00 to 23:59. One search does not show
that: the rest may come with the next. So nothing is refused. Before the answer is shown, the hours of all searches are set
against those of the question, and what is missing is read by the program itself, under the conditions of the search that
stopped short.
"""
from dataclasses import dataclass
from datetime import date

from . import canvas_dates

DAY = 24 * 60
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
    when: str
    days: frozenset | None
    start: str | None
    stop: str | None
    books: tuple
    block: str = ""

    @property
    def parts(self):
        return _parts(self.days, self.start or "00:00", self.stop or "23:59")

    @property
    def timed(self):
        return bool(self.start or self.stop)

    def holds(self):
        return {key: value for key, value in self.given.items() if key not in _VIEW}.items()


def search(given, when, books):
    """`given`: the conditions as settled. `when`: the words for the day without the hours. `books`: their first and last day."""
    days = None
    if "when" in given:
        low, high = (date.fromisoformat(str(one)).toordinal() for one in books)
        # Outside the books there is nothing to miss.
        days = frozenset(day for a, b in given["when"] for day in range(max(a.toordinal(), low - 1), min(b.toordinal(), high) + 1))
    rest = {key: str(value) if key in ("over", "at_least", "under", "at_most") else value for key, value in given.items()
            if key not in ("when", "clock_from", "clock_to", "sources")}
    return Search(rest, when, days, given.get("clock_from"), given.get("clock_to"), books)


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
    parts = [part for other in searches if other.holds() <= one.holds() and (other.timed or not one.timed) for part in other.parts]
    return not _missing(_parts(_nights(one, way), *way), parts, one.books)


def _overlap(one, way):
    minutes = frozenset().union(*(found for _, found in one.parts))
    asked = frozenset().union(*_minutes(*way))
    return len(minutes & asked), -len(asked)


def short(facts, alone=None):
    """[(search, (from, to))]: the stretches of the question that no search went through, each with the search that came
    nearest. `alone`: a search that goes into a file, held to the stretches it looked into. Another part may have the rest."""
    asked = canvas_dates.hours(facts.question)
    if not asked:
        return []
    searches, found = [alone] if alone else facts.searches, []
    if not searches:
        # Only free queries were read, whose hours are not known here.
        return [(Search({}, "", None, None, None, ()), ways[0]) for ways in asked] if facts.flows or facts.nothing else []
    done = set()
    for one in searches:
        near = [(at, ways) for at, ways in enumerate(asked) if any(_overlap(one, way)[0] for way in ways)]
        if not one.timed and one.days is None:
            continue  # It holds every hour, and says so.
        whole = [at for at, ways in near if any(_covers(searches, one, way) for way in ways)]
        done.update(whole)
        if not whole:
            found += [(one, at, max(ways, key=lambda way: _overlap(one, way))) for at, ways in near]
            done.update(at for at, _ in near)
    if not alone and (timed := [one for one in searches if one.timed]):
        found += [(timed[-1], at, max(ways, key=lambda way: _overlap(timed[-1], way))) for at, ways in enumerate(asked) if at not in done]
    return list({(tuple(sorted(one.given.items())), one.when, way): (one, way) for one, _, way in found}.values())


def conditions(one, way):
    """What to ask to have the whole stretch, each a set of arguments of the tool."""
    nights = _nights(one, way)
    clock = {"clock_from": way[0], "clock_to": way[1]}
    if nights == one.days:
        return [{**one.given, **({"when": one.when} if one.when else {}), **clock}]
    spans = []
    for day in sorted(nights):
        if spans and spans[-1][1] == day - 1:
            spans[-1][1] = day
        else:
            spans.append([day, day])
    return [{**one.given, "when": " 到 ".join(date.fromordinal(day).isoformat() for day in span), **clock} for span in spans]


def fuller(facts):
    """The results that a later one of the same conditions takes in, where the question did not ask for them by themselves."""
    asked = canvas_dates.hours(facts.question)
    told = {one.block for one in facts.searches if any(_covers([one], one, way) for ways in asked for way in ways)}
    return {one.block for one in facts.searches if one.timed and one.block not in told and any(
        other.block != one.block and other.block in told and other.given == one.given and not _missing(one.parts, other.parts, one.books)
        for other in facts.searches)} if asked else set()


def told(facts, alone=None):
    """What to say of the hours that are still missing."""
    ways = dict.fromkeys(way for _, way in short(facts, alone))
    return "问到的每天 " + "、".join(f"{a} 至{'次日' if a > b else ''} {b}" for a, b in ways) + " 没有确认查全，以上结果可能不全。" if ways else ""
