"""Exercise the native index-only and read-only MCP paths. Run only in lite_box."""
from pathlib import Path
import os
import socket
import sys
from threading import Lock
from time import monotonic_ns

from app.services.knowledge import engine, library, paths
from app.services.knowledge.relay import Relay
from driver import Client
from kb_guard import (ASK, EMBED, INDEX, NATIVE, PINNED, SOURCE, Boundary, check,
                      check_tools, encode, evidence, proof, verified_sources)
from worker import QWEN

BUNDLE = Path('/engine')
BOOKS = Path('/books')
SEARCH = 'search_knowledge'
STEPS = ('stage', 'ready', 'uploaded', 'processing', 'chunks', 'candidate', 'cold_verified')


def covered(provider):
    check(not provider.model_failed and provider.calls and all(v['role'] == 'embedding' and
          v.get('code') == 200 and v.get('ms', -1) >= 0 and not v.get('transport')
          for v in provider.calls), 'failed or non-embedding upstream')
    return [dict(wire=v['sha256'], ms=v['ms'], bytes=v['size'], code=v['code'])
            for v in provider.calls]


def relay(manager, config, priority):
    return Relay(manager, config['key'], config['port'], model=QWEN, embedding=EMBED,
                 generation=False, priority=priority)


def run(root):
    check(socket.if_nameindex() == [(1, 'lo')] and os.environ.get('FUND_DATA_DIR') == str(BOOKS)
          and paths.knowledge_root() == BOOKS/'knowledge' and not any(BOOKS.iterdir()) and
          BUNDLE.resolve() == BUNDLE and (BUNDLE/engine.EXECUTABLE).is_file()
          and (root/(EMBED+'.gguf')).is_file() and not (root/(QWEN+'.gguf')).exists(),
          'isolation')
    dest = paths.case_root(1)
    began = monotonic_ns()
    lock = Lock()
    with Path('/results/events').open('x') as events:
        def emit(event, **data):
            with lock:
                print(encode(dict(kind=event, ns=monotonic_ns()-began, **data)), file=events, flush=True)

        def progress(stage, **_):
            check(stage in STEPS, 'unregistered import stage')
            emit('progress', stage=stage)

        emit('open', profile=NATIVE, source=SOURCE, supervisor=PINNED)
        config = library.seed(dest)
        with library.own(dest), Client(root, 'serial') as client:
            before = library.state(dest)
            check(before['head'] is None and before['sequence'] == 0 and not before['lineage'], 'not empty')
            def current():
                return library.state(dest) == before

            manager = Boundary(client, emit)
            material = [(name, s.encode()) for name, s in INDEX]
            # Programmatic import, preserving the application's index-only flag,
            # four-second settling condition, integrity check and fresh open.
            with relay(manager, config, 'batch') as provider:
                emit('import_start')
                with manager.authorized('index', 0, current):
                    head = library.add(dest, material, provider, progress, base=before, publish=False,
                                       engine=BUNDLE, embedding=EMBED, index_only=True)
                emit('import_end', calls=covered(provider))
                check(current(), 'head change')
                try:
                    library.add(dest, material[:1]*2, provider, progress, base=before, publish=False,
                                engine=BUNDLE, embedding=EMBED, index_only=True)
                except ValueError as exc:
                    check(str(exc) == 'Duplicate source', 'unexpected source refusal')
                else:
                    raise ValueError('duplicate import')
                emit('duplicate_denied', unchanged=current(), calls=len(provider.calls))

            view = library.snapshot(dest, head)
            fingerprint = proof(view)
            def fresh():
                return current() and proof(library.snapshot(dest, head)) == fingerprint

            with relay(manager, config, 'foreground') as questions:
                emit('cold_open')
                with library.serve(dest, head, engine=BUNDLE) as store:
                    check_tools(engine.mcp(store))
                    originals = verified_sources(view, lambda item: library.original_copy(store, item))
                    emit('cold_verified', originals=originals, unchanged=fresh())
                    for n, text in enumerate(ASK, 1):
                        args = dict(query=text, limit=3)
                        count = len(questions.calls)
                        emit('lookup_start', ordinal=n, request=proof([SEARCH, args]))
                        with manager.authorized('lookup', n, fresh):
                            result = engine.mcp(store, SEARCH, args)
                            observation = evidence(result, n)
                        calls = covered(questions)[count:]
                        check(len(calls) == 1 and fresh(), 'missing query embedding or changed source')
                        again = verified_sources(view, lambda item: library.original_copy(store, item))
                        check(again == originals and fresh(), 'reread failure')
                        emit('lookup_end', **observation, calls=calls, originals=again)
                emit('engine_closed', calls=len(covered(questions)))
            check(fresh() and not manager.denied and manager.current is None and
                  manager.seen == set(range(4)) and not client.inputs and not client.ready,
                  'open grant or unfinished request')
            emit('worker', footprint=client.footprint(), state=client.command('status'))
        check(current(), 'unrequested publication')
        emit('closed', head_unchanged=True)


if __name__ == '__main__':
    run(Path(sys.argv[1]))
