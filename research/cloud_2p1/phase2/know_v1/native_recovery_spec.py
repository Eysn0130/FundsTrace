"""Public set and authorization checks only. No run, reader, model or key."""
from copy import deepcopy
from . import native_recovery as plan
from ..engine import require
from ..fresh import binary


def refused(function, *args):
    try:
        function(*args)
    except ValueError:
        return 1
    raise ValueError("unsafe recovery accepted")


def checks():
    order = list("abcdef")
    simple = dict(kind="controls",mode="registered",order=order,
                  questions={s:{"public_marker":n} for n,s in enumerate(order)})
    before = binary(simple)
    items = [plan.tail(simple,v) for v in ("fourth","fifth","sixth")]
    require([q["order"] for q in items] == [["d"],["e"],["f"]] and
            [q["questions"] for q in items] == [{k:simple["questions"][k]} for k in "def"]
            and all(q["kind"] == "controls" and q["mode"] == "registered" for q in items)
            and binary(simple) == before, "wrong residual set")
    require(plan.stages("restore") == ("withdraw","empty") and
            all(plan.stages(s) == ("measure","withdraw","empty") for s in plan.SLOTS[1:]),
            "missing retirement")
    count = 0
    for invalid in ("restore","third","repeat"):
        count += refused(plan.tail,simple,invalid)
    for change in (dict(mode="pinned"),dict(kind="historical"),dict(order=order[1:]),
                   dict(order=order[:3]+order[:3]),dict(order=order[::-1]),
                   dict(questions={"a":{}}),dict(questions={**simple["questions"],"g":{}})):
        count += refused(plan.tail,{**simple,**change},"fourth")
    for stage,context in (("measure","restore"),("measure","original"),("skip","remaining"),
                          ("withdraw","reference"),("probe","restore")):
        count += refused(plan.command,None,stage,context)
    names = {s:"stop-"+str(n)*24 for n,s in enumerate(plan.SLOTS)}
    plan.unique(names)
    for bad in (dict(fourth=names["restore"]),dict(sixth=names["fifth"]),dict(seventh="stop-"+"f"*24),
                dict(restore="outside"),dict(fourth="stop-"+"g"*24)):
        count += refused(plan.unique,{**names, **bad})
    one = deepcopy(names)
    del one["sixth"]
    count += refused(plan.unique,one)
    plan.virgin(False,[])
    for exists,previous in ((True,[]),(False,["start"]),(False,["log"]),(False,["exit"]),
                            (False,["prepared"]),(True,["start","exit"]),(None,[])):
        count += refused(plan.virgin,exists,previous)
    require(count == 28, "lost denial")
    return count


if __name__ == "__main__":
    print("RESULT denied",checks())
