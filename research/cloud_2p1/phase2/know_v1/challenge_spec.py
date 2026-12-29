"""Open independent cross-checks only. Never loads the actual held-out questions or trial key."""
from collections import Counter
from dataclasses import replace
from copy import deepcopy

from ..engine import require
from . import challenge, native_author, readiness


def attack(sample):
    tables = [[row.split(",") for row in body.decode().splitlines()] for body in sample.bodies]

    def edit(member,row,column,replaced):
        current = deepcopy(tables)
        current[member][row][column] = replaced
        rendered = tuple(("\n".join(",".join(v) for v in ledger)+"\n").encode() for ledger in current)
        require(rendered != sample.bodies,"unchanged counterexample")
        return replace(sample,bodies=rendered)

    if sample.kind=="direction":
        yield edit(0,-1,3,"9.999")
        yield edit(0,-1,3,"9999.00")
        yield edit(0,-1,2,"借" if tables[0][-1][2]=="贷" else "贷")
        yield edit(0,1,6,"")
        yield edit(0,4,4,"")
        yield edit(0,1,1,"9.9")
        yield edit(0,3,0,tables[0][1][0])
        yield edit(0,1,2,"D")
    elif sample.kind=="issuer":
        rival, = [idx for idx,tab in enumerate(tables) if len(tab)==3]
        yield edit(rival,-1,11,"")
        yield edit(rival,-1,3,"借")
        yield edit(rival,1,14,"网银撤回")
        yield edit(rival,2,14,"入账冲正")
        yield edit(rival,1,10,"SYN-OTHER")
        yield edit(rival,1,0,tables[rival][1][0][:10])
        yield edit(rival,1,5,"0.00")
        yield edit(rival,1,7,tables[rival][2][7])
        yield edit(rival,1,6,"EUR")
        yield edit(1-rival,1,1,tables[rival][2][1])
        yield replace(sample,bodies=sample.bodies[:1])
    else:
        yield edit(0,1,8,"")
        yield edit(0,1,8,"0.00")
        yield edit(0,-1,8,"5.88")
        yield edit(0,2,7,"EUR")
        yield edit(0,3,9,"退汇")
        yield edit(0,4,5,"进")
        yield edit(0,4,0,tables[0][3][0])
        yield replace(sample,manifest=sample.manifest[:-1])
        yield replace(sample,manifest=(sample.ids[0],)*len(sample.ids))
        yield replace(sample,ids=sample.ids[:-1],manifest=sample.ids[:-1])


def verify():
    totals = Counter()
    for n in range(32):
        inputs,answers=native_author.generate("public-operator-validation-"+str(n))
        for key,sample in readiness.samples(inputs).items():
            result = challenge.inspect(sample)
            target = answers[key]
            totals[sample.kind] += 1
            if target["claim"] == "unknown":
                require(result["conclusion"] == {"claim":"unknown"} and result["reason"], "certainty")
            else:
                require(result["conclusion"] == target, "book, event, bounds or opening error")
                for alt in attack(sample):
                    require(challenge.inspect(alt)["conclusion"] == {"claim":"unknown"}, "survived mutation")
                    totals["rejected_"+sample.kind] += 1
    require(totals == Counter(direction=64,issuer=64,window=64,
                              rejected_direction=256,rejected_issuer=352,rejected_window=320), "denominator")
    print("independent open checks",dict(totals))


if __name__ == "__main__":
    verify()
