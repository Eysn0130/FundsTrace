"""Public, disposable copies of the earlier pilot observations. No application execution."""
from copy import deepcopy
import sys

from .. import fresh
from ..engine import require
from ..fresh import binary,digest
from . import opening_history as archive,opening_practice as pilot


def controls():
    folder,packets,stamp = pilot.bound()
    receipt,rows = archive.history(folder,packets,stamp)
    require(digest(binary(rows))==receipt["archive"],"wrong public history")
    base = {s:items[:5] for s,items in rows.items()}
    raw = packets[:5]
    require(archive.inventory(raw,base,5)==digest(binary(base)),"wrong public matrix")
    refusals = 0

    def refuse(sources,records,size=5):
        nonlocal refusals
        try:
            archive.inventory(sources,records,size)
        except ValueError:
            refusals += 1
            return
        raise ValueError("accepted a damaged matrix")

    refuse(packets,rows,6)
    refuse(raw,base,4)
    refuse(raw,base,True)
    refuse(raw[:-1],base)
    refuse(list(reversed(raw)),base)
    refuse([raw[0],*raw[:-1]],base)
    refuse(raw,dict(base,extra=[]))
    for phase in pilot.STAGES:
        refuse(raw,{s:v for s,v in base.items() if s!=phase})
        refuse(raw,dict(base,**{phase:base[phase][1:]}))
        refuse(raw,dict(base,**{phase:base[phase]+base[phase][:1]}))
    changed = deepcopy(base)
    changed["apply"][1]["case"] = changed["apply"][0]["case"]
    refuse(raw,changed)
    changed = deepcopy(base)
    changed["apply"][1]["source"]["upload"] = changed["apply"][0]["source"]["upload"]
    refuse(raw,changed)
    changed = deepcopy(base)
    changed["cold"][0],changed["cold"][1] = changed["cold"][1],changed["cold"][0]
    refuse(raw,changed)
    changed = deepcopy(base)
    changed["retire"][0],changed["retire"][3] = changed["retire"][3],changed["retire"][0]
    refuse(raw,changed)
    changed = deepcopy(base)
    changed["empty"][0]["empty"] = False
    refuse(raw,changed)
    require(refusals==24,"missing controls")
    return refusals


if __name__=="__main__":
    sys.path.insert(0,str(fresh.ROOT/"tests"))
    print("RESULT",controls(),"public matrix refusals")
