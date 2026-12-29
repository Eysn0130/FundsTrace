"""Fresh local-only process for the original repository's synthetic API fixtures."""
from contextlib import contextmanager
from pathlib import Path
import os
import sys
import tempfile

ROOT = Path(__file__).resolve().parent
SCRATCH = ROOT / ".local"


@contextmanager
def client_at(folder):
    if not __debug__:
        raise RuntimeError("synthetic test fixtures require assertions")
    if "app.main" in sys.modules or "app.db" in sys.modules:
        raise RuntimeError("use a new interpreter before loading the application")
    if folder.parent != SCRATCH or not folder.name.startswith("tmp"):
        raise ValueError("require a fresh research scratch directory")
    os.environ.update(FUND_DATA_DIR=str(folder / "data"), MPLCONFIGDIR=str(folder / "mpl"),
                      FUNDS_TRACE_LICENSE_SECRET="synthetic-regression-key-not-for-use")
    os.environ.pop("FUNDS_TRACE_LICENSE_PUBLIC_KEY_FILE", None)
    sys.path.insert(0, str(ROOT.parents[1] / "tests"))
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import upgrade_reread
    with TestClient(app) as client:
        upgrade_reread.wait_idle(30)
        yield client


@contextmanager
def fresh_client():
    SCRATCH.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=SCRATCH) as folder, client_at(Path(folder)) as client:
        yield client


def statement_bytes(statement):
    import csv
    import io
    body = io.StringIO()
    writer = csv.writer(body, lineterminator="\n")
    writer.writerows([statement.header, *statement.rows])
    return body.getvalue().encode()
