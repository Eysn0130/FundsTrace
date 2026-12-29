"""Observe a pinned parser's return or raise, without retaining or changing frames."""
from contextlib import contextmanager
from pathlib import Path
from time import monotonic_ns

from clock_v1 import digest,replace

WIRE='ec1b511819ab9f8e570f27449ccf54d184a85a5e41d8cae8c0bacf8f71549bf7'
GATE='d6acbd8b6491513f4960a3d69815ec01f518284ea317db20b7339154364533db'
CLASSES=('TerminalFailure','MixedSubmission','ValueError','TypeError','KeyError',
         'AttributeError','RecursionError','other','returned')


def traced(reader,trace,source):
    def read(raw,protocol):
        ident=digest(raw)
        start=monotonic_ns()
        category='returned'
        line=None
        try:
            return reader(raw,protocol)
        except BaseException as error:
            category=type(error).__name__
            if category not in CLASSES[:-2]:
                category='other'
            # Only record a source line in the verified parser. Never serialize
            # arguments, locals, exception text, frames, model IDs or response text.
            tail=error.__traceback__
            while tail:
                if tail.tb_frame.f_code.co_filename==source:
                    line=tail.tb_lineno
                tail=tail.tb_next
            raise
        finally:
            trace.log('framing',body=ident,result=category,line=line,elapsed_ns=monotonic_ns()-start)
    return read


@contextmanager
def observe(trace):
    from app.services import official_review_gateway as gate,official_review_wire as wire
    if (gate.wire is not wire or digest(Path(gate.__file__).read_bytes())!=GATE or
            digest(Path(wire.__file__).read_bytes())!=WIRE):
        raise ValueError('reader identity')
    original=wire.closing
    def generated(protocol,answer):
        # A locally serialized hand-in can be read by the same parser.
        # Do not attribute the synthetic closing stream to a model POST.
        start=monotonic_ns()
        raw=original(protocol,answer)
        elapsed=monotonic_ns()-start
        trace.log('closing_generated',body=digest(raw),elapsed_ns=elapsed)
        return raw
    with replace(wire,'closing',generated),replace(wire,'terminal',traced(wire.terminal,trace,wire.__file__)):
        yield
