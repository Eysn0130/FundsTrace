"""Public bookkeeping controls only. No model reply or authored trial data."""
from copy import deepcopy

from ..engine import require
from . import native_archive as archive, native_transport as audit


def refused(function,*args):
    try:
        function(*args)
    except ValueError:
        return 1
    raise ValueError("invalid accounting accepted")


def public():
    names = list("ABCDEF")
    rows = dict.fromkeys(names,("open",("single","two"),True))
    rows.update(C=("open",("single",),False),D=("unavailable",(),True),E=("rule_present",(),True))
    archive.coverage(names,names,rows)
    rejected = 0
    for order in (names[:5],names[::-1],names[:5]+names[:1],names+["G"]):
        rejected += refused(archive.coverage,names,order,rows)
    for key in names:
        reduced = deepcopy(rows)
        del reduced[key]
        rejected += refused(archive.coverage,names,names,reduced)
        changed = deepcopy(rows)
        kind,arms,ended = changed[key]
        changed[key] = (kind,arms,not ended)
        rejected += refused(archive.coverage,names,names,changed)
    for key,entry in (("A",("open",("two","single"),True)), ("B",("rule_present",(),True)),
                      ("C",("open",("single","two"),False)), ("C",("open",(),False)),
                      ("D",("unavailable",("single",),True)), ("E",("rule_present",("two",),True)),
                      ("F",("open",("single","single"),True)), ("F",("unknown",(),True)),
                      ("B",("open",("single","two"),1))):
        rejected += refused(archive.coverage,names,names,{**rows,key:entry})
    require(rejected==25, "lost population control")
    # Integer cardinalities only. These are arithmetic examples, never trial results.
    counts = dict(positions=10,open=6,unavailable=1,rule_present=3,business_actions=3,
                  business_withheld=7,business_empty=10,complete=9,interrupted=1,
                  single_observed=6,single_first_complete=4,single_failure=2,two_observed=5,
                  two_first_complete=4,two_failure=1,eligible=3,blind_sent=2,blind_vote=2,
                  disclosed=2,terminal_receipt=1,valid_terminal=1,unanimous=2,agreed_above_gate=1)
    audit.conserved(counts)
    for k,v in (("positions",True),("open",5),("unavailable",0),("rule_present",4),("business_empty",9),
                ("business_withheld",6),("complete",10),("interrupted",0),("single_observed",5),
                ("single_first_complete",6),("two_first_complete",5),("two_failure",0),
                ("single_timeout",7),("two_timeout",-1),("single_abstained",5),("unanimous",5),
                ("agreed_above_gate",3),("eligible",1),("blind_sent",4),("blind_vote",1),
                ("disclosed",3),("terminal_receipt",3),("valid_terminal",2),("changed_consensus",2),
                ("terminal_abstained",2),("program_release",1),("model_write_credit",1)):
        rejected += refused(audit.conserved,{**counts,k:v})
    require(rejected==52, "lost conservation control")
    return rejected


if __name__=="__main__":
    print("RESULT denied",public())
