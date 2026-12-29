"""Confirm the CLI can create its own inner namespace before starting a timed run."""
import sys
from pathlib import Path
from sessions import skill,INSTRUCTION
from driver import Client
from worker import check,encode,sha
r=Path(sys.argv[1])
value=skill(r)
check(value==INSTRUCTION,'skill unavailable')
with Client(r) as c:
    state=c.command('status')
    check(not state['workers'] and state['starts']==0,'worker before demand')
    Path(sys.argv[2]).write_text(encode(dict(skill=sha(value.encode()),state=state)))
