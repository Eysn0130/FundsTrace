"""Instrument synthetic initialization without changing any startup timeout."""
from pathlib import Path
import os
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from runtime import ROOT, check_target, write

check_target()
marks = {}
start = time.monotonic()


def step(name):
    marks[name] = round(time.monotonic() - start, 2)
    print(name, marks[name], flush=True)
    write(ROOT / "logs/host-profile.json", marks)


with tempfile.TemporaryDirectory(prefix="host-probe-", dir=ROOT / "scratch") as tmp:
    os.environ.update(FUND_DATA_DIR=tmp, MPLCONFIGDIR=str(Path(tmp)/"mpl"), FTKB_SAMPLE="test2")
    os.chdir(ROOT / "host")
    step("start")
    import desktop_synthetic
    from app import db
    step("db")
    from app import importer
    step("importer")
    desktop_synthetic.seed()
    step("seed")
    from app.main import app
    step("FastAPI")
    import knowledge_surface
    step("surface")
    knowledge_surface.attach(app)
    step("attach")
    from app.services import imports
    import uvicorn
    step("uvicorn")
    db._con.close()
    step("closed")
