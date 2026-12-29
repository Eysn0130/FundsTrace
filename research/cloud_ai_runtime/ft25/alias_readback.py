"""Alias two immutable producers. This offline readback cannot mint a grant or decision."""
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
import re
import subprocess
import sys

from delivery_join import APPROVED, REFERENCE, chain, digest, observation
from publish_cut import inspect as inspect_cut
from publish_replay import BASE, CONTROL, RUNTIME, validate
from readback_v1 import FILE, ONE, POST, PUBLISHED, check, decode, encode, pin, sha
from metrics import trial

SEMANTIC = '2ddc9b69273a8044fef76da60eebcf12917d9c4b'
RUNTIME_SIDE = 'b43dd0763fad026d248b213981d9e233587ad112'
REJECTION = 'bf671882bfe05ed536364ad8b1a8793dc293a8b9'
OWNER_BYTES = '3ec0e6bceaf4fe7ac62266b06dd4f3c560e12f7312ee8dccf411df477fd97468'
CONTRACT = '1c943627a3d5b0b2245c2e944a20a059f2b95af41380a75bf7742210d91cb859'
SIDE_BYTES = '6817d93418bbe2f6a939dfb0a1164300edb7047358edc1677c64d5597fc02c83'
PARTIAL = '355ffd673fd9a07fe84989e8c91e6e54bbef83d24450d5ee9c662dc849cc5b1a'
PROFILE = 'ft25-attempt/1'
CLARIFICATION = '3fb191d582963db176d321632a72c52b96eb6954'
RULES = 'c4709041c198464bb587d80a8ea54a1bc5552592259e4c19dcb0070933389a88'
GOLDEN = '31ae00d81aebd25a9fff473e80e64f36ed1f77031dd7d3f344f375d0a98cf109'
READBACK = '5e340615b0d8a7862d142f1cab2000f64ae70d12'
PEER_CHECKS = '76d251235e06c4f5baf554ef33ecc53325ba51522d2d74f0fd7d58d3aa7ec233'
STATE = ('proposed', 'delivered', 'verified', 'adopted', 'answer', 'score', 'stage',
         'terminal_match', 'gate_passed', 'reason', 'correlation_id')
ORDERS = {'ab': ['window', 'issuer'], 'ba': ['issuer', 'window']}


def local(revision, name, signature):
    filename = 'ft25_' + name + '.json'
    data = (BASE / filename).read_bytes()
    historical = subprocess.check_output(
        ['git', 'show', revision + ':research/cloud_ai_runtime/evidence/' + filename])
    check(data == historical and sha(data) == signature, 'stale')
    return decode(data)


def read_inputs(directory, transport):
    raw = transport.read_bytes()
    check(pin(directory / 'SEMANTICS.md') == CONTRACT and sha(raw) == FILE,
          'stale')
    check(pin(directory / 'COMPATIBILITY.md') == RULES, 'stale')
    golden = (directory / 'attempt_vectors.json').read_bytes()
    peer = (directory / 'attempt_checks.json').read_bytes()
    check(sha(golden) == GOLDEN and sha(peer) == PEER_CHECKS, 'stale')
    for order in ORDERS:
        n = 'registered_' + order
        local(REFERENCE, n, CONTROL[n])
    local(REJECTION, 'delivery_reference', SIDE_BYTES)
    semantic = (directory / 'reference_readback.json').read_bytes()
    check(sha(semantic) == OWNER_BYTES, 'stale')
    return (decode(semantic), local(RUNTIME_SIDE, 'delivery_reference', SIDE_BYTES),
            {o: local(REFERENCE, 'reference_'+o, APPROVED['reference_'+o]) for o in ORDERS},
            local(REJECTION, 'pinned_ab_cut', PARTIAL), decode(raw),
            decode(golden), decode(peer))


def unique(rows, key):
    out = {}
    for row in rows:
        index = key(row)
        check(index not in out, 'unsupported_scope')
        out[index] = row
    return out


def witness(doc, order, mode):
    check(doc['name'] == mode+'_'+order and doc['mode'] == mode and
          doc['order'] == ORDERS[order], 'stale')
    check(set(doc['cases']) == set(PUBLISHED), 'missing_constraint')
    check(doc['overall_seconds'] == 1800, 'unverified')
    adapter = doc['adapter']
    check(adapter['executable'] == doc['code']['ft25-runtime'] == RUNTIME and
          adapter['mode'] == mode and adapter['bindings'] == 4, 'runtime')
    expected = [(k, a) for k in doc['order'] for a in ('single', 'two')]
    check([(v['case'], v['arm']) for v in adapter['arms']] == expected, 'unsupported_scope')
    for a in adapter['arms']:
        leg = doc['cases'][a['case']][a['arm']]
        count = sum(p['path'] in (POST, ONE) for p in leg['posts'])
        calls = len(leg['review']['tools']) if a['arm'] == 'two' else 0
        check((a['responses'], a['calls']) == (count, calls), 'missing_constraint')


def ordered(row, original):
    check(row['request_bytes'] == original['request_bytes'] and
          row['request_sha256'] == original['request_sha256'] and
          row['source'] == original['sources'] and row['presentation'] == original['presentation'],
          'different input or source')
    two = row['two']
    review = two['review']
    tools = review['tools']
    count = len(tools)
    check(count == review['attempted_tool_reads'] == review['forwarded_tool_reads'] and
          review['turns'] == count+2 and count > 0 and review['gate_unchanged'] is True,
          'missing_constraint')
    for k in ('result_sha256', 'call_id_sha256'):
        check(len({t[k] for t in tools}) == count, 'repeated tool identity')
    return chain(two, original['two']['review']['offered'])


def denied(row):
    check(row['answer'] == {'status': 'withheld'} and row['adopted'] is False and
          row['gate_passed'] is False and row['score'] is None, 'unqualified result')


def pair(order, kind, owner, runtime, archive, source):
    name = 'reference_' + order
    row = archive['cases'][kind]
    shared = ordered(row, source['cases'][kind])
    check(runtime['revision'] == REFERENCE and runtime['archive'] == APPROVED[name], 'stale')
    check(owner['request_bytes'] == row['request_bytes'] == PUBLISHED[kind][0] and
          owner['request_sha256'] == runtime['request_sha256'] == PUBLISHED[kind][1] and
          owner['tool_chain_sha256'] == runtime['tool_chain_sha256'] == shared and
          owner['kind'] == runtime['kind'] == kind and runtime['name'] == name, 'unverified')
    # Recheck the original runtime fields but do not derive either producer's ID.
    observed = observation(archive, kind, source, REFERENCE)
    for key in observed.keys() - {'correlation_id'}:
        check(encode(observed[key]) == encode(runtime[key]), 'different runtime observation')
    for key in observed.keys() - {'correlation_id', 'verified', 'name', 'revision',
                                  'eligible', 'complete_investigation'}:
        check(encode(owner[key]) == encode(runtime[key]), 'different producer observation')
    denied(runtime)
    denied(owner)
    check(runtime['verified'] is None and owner['verified'] is False, 'verification conflation')
    key = dict(revision=REFERENCE, name=name, archive=APPROVED[name], arm='two',
               order=archive['order'], kind=kind, request_sha256=row['request_sha256'],
               request_bytes=row['request_bytes'], tool_chain_sha256=shared)
    attempt = digest(dict(**key, source=row['source'], presentation=row['presentation']))
    return dict(**key, attempt_sha256=attempt, tools=runtime['forwarded'],
                runtime={k: runtime[k] for k in STATE}, business={k: owner[k] for k in STATE},
                recorded_adoptions=row['adoptions'], measured_financial_write=None)


def partial(doc, old):
    inspect_cut(doc)
    witness(doc, 'ab', 'pinned')
    trial(doc)
    row = doc['cases']['window']
    review = row['two']['review']
    last = row['two']['posts'][-1]
    end = last['response']
    cut = row['cutoff']
    signature = ordered(row, old['cases']['window'])
    check(doc['eligible_for_speedup'] is False and review['terminal_match'] is False and
          last['path'] == POST and last['headers']['chunked'] is True and
          last['headers']['status'] == 200 and end['chunk_bytes'] == end['size'] == 131073 and
          end['size'] == cut['limit_bytes']+1 and 'done' not in end and
          cut['remaining_s'] > 0 and row['adoptions'] == 0 and row['score'] is None,
          'not the rejected prefix')
    return dict(archive=PARTIAL, revision=REJECTION, order='ab', kind='window', arm='two',
                request_sha256=row['request_sha256'], tool_chain_sha256=signature,
                forwarded=review['forwarded_tool_reads'], last_request_sha256=last['sha256'],
                prefix_sha256=end['prefix_sha256'], limit_bytes=cut['limit_bytes'],
                observed_bytes=end['size'], terminator_observed=False,
                terminal_match=review['terminal_match'], remaining_s=cut['remaining_s'],
                stage=review['stage'], reason=review['review_reason'],
                frozen_observer=doc['frozen_observer'], eligible_for_speedup=False,
                business=None, verified=None, recorded_adoptions=row['adoptions'],
                measured_financial_write=None, score=row['score'])


def aliases(owner, side, records, rejected, source, golden, peer):
    check(golden['schema'] == peer['schema'] == PROFILE, 'unsupported_version')
    check(golden['arm'] == 'two', 'unsupported_scope')
    check(peer['business_revision'] == SEMANTIC and peer['business_source'] == OWNER_BYTES and
          peer['runtime_revisions'] == [RUNTIME_SIDE, REJECTION] and
          peer['runtime_source'] == SIDE_BYTES and peer['golden'] == GOLDEN, 'stale')
    check(owner['peer'] == REFERENCE, 'stale')
    check(golden['runtime_verified'] is None and golden['business_verified'] is False and
          golden['recorded_adoptions'] == 0 and golden['measured_financial_write'] is None,
          'unverified')
    check(side['schema'] == 'ft25-semantic/1' and side['operator'] == 'settled-transfer.1' and
          side['evidence_revision'] == 'synthetic-interchange-rule/1', 'unsupported_version')
    check(owner['projection'] == 'synthetic-order-v1' and
          owner['selected'] is owner['local_inference'] is False and
          side['executable'] == RUNTIME and all(d['synthetic_only'] is True and
          d['production'] is d['activation'] is False for d in (owner, side, golden, peer)), 'unsupported_scope')
    check(set(owner['observations']) == set(records) == set(ORDERS), 'missing_constraint')
    runtime = unique(side['observations'], lambda r: (r['name'], r['kind']))
    check(set(runtime) == {(n, k) for n in APPROVED for k in PUBLISHED}, 'missing_constraint')
    rows = []
    used = set()
    for order in ORDERS:
        archive = records[order]
        witness(archive, order, 'reference')
        validate(archive)
        pack = owner['observations'][order]
        name = 'reference_' + order
        check(pack['archive'] == APPROVED[name] and pack['registered'] == CONTROL['registered_'+order]
              and pack['bindings'] == 4 and pack['executable'] == RUNTIME
              and pack['checkout'] == archive['checkout'], 'stale')
        cases = unique(pack['cases'], lambda c: c['kind'])
        check(set(cases) == set(PUBLISHED), 'missing_constraint')
        for kind in ORDERS[order]:
            item = pair(order, kind, cases[kind], runtime[name, kind], archive, source)
            for producer in ('runtime', 'business'):
                label = item[producer]['correlation_id']
                check(type(label) is str and re.fullmatch('syn-ft25-[a-z0-9-]{1,32}', label)
                      and label not in used, 'unsupported_scope')
                used.add(label)
            rows.append(item)
    # Business proof status originates only in the pinned independent output.
    check(len(rows) == len({r['attempt_sha256'] for r in rows}) == 4, 'unsupported_scope')
    checks = unique(peer['observations'], lambda r: r['attempt_sha256'])
    check(len(checks) == len(golden['expect']) == 4, 'missing_constraint')
    for row, expected in zip(rows, golden['expect'], strict=True):
        independent = checks.get(row['attempt_sha256'])
        check(independent is not None, 'unverified')
        row['proof'] = independent['proof']
        observed = [row['name'][-2:], row['kind'], row['tools'], row['runtime']['terminal_match'],
                    row['runtime']['reason'], row['proof']]
        check(digest(row) == digest(independent) and encode(observed) == encode(expected),
              'unverified')
    return dict(schema=PROFILE, semantic_schema=side['schema'], operator=side['operator'],
                evidence_revision=side['evidence_revision'], contract=CONTRACT, synthetic_only=True,
                activation=False, production=False, business_revision=SEMANTIC,
                business_source=OWNER_BYTES, runtime_revisions=[RUNTIME_SIDE, REJECTION],
                runtime_source=SIDE_BYTES, reference_revision=REFERENCE, transport=FILE,
                clarification=CLARIFICATION, rules=RULES, golden=GOLDEN,
                independent_revision=READBACK, independent_sha256=PEER_CHECKS,
                executable=RUNTIME, observations=rows, unmatched=partial(rejected, source))


@dataclass(frozen=True)
class Snapshot:
    """Trusted read-side binding. Never serialized or accepted from an observation."""
    grant: object
    edition: int
    revision: str
    issued: int
    until: int
    deadline_ns: int


@dataclass(frozen=True)
class View:
    snapshot: Snapshot
    epoch_s: int
    monotonic_ns: int
    revoked: bool = False
    cancelled: bool = False


class Comparison:
    """One publication under the caller's lock. No ticket or live authority in the result."""
    def __init__(self, expected, current):
        self.expected, self.current = expected, current
        self.closed = None
        self.guard = Lock()
        self.last = (0, 0)

    def confirm(self):
        check(self.closed is None, self.closed)
        v = self.current()
        s = self.expected
        check(isinstance(v, View) and isinstance(s, Snapshot) and s.grant is not None,
              'missing_constraint')
        check(v.snapshot == s and v.snapshot.grant is s.grant and s.revision == SEMANTIC, 'stale')
        check(v.revoked is False, 'revoked')
        check(v.cancelled is False, 'cancelled')
        check(all(type(x) is int and x > 0 for x in
                  (s.edition, s.issued, s.until, s.deadline_ns, v.epoch_s, v.monotonic_ns)),
              'missing_constraint')
        check(self.last[0] <= v.epoch_s and self.last[1] <= v.monotonic_ns, 'stale')
        check(s.issued <= v.epoch_s < s.until, 'expired')
        check(v.monotonic_ns < s.deadline_ns, 'timeout')
        self.last = v.epoch_s, v.monotonic_ns

    def read(self, load):
        # The caller holds its publication lock. Block a second use or reentrant callback.
        check(self.guard.acquire(blocking=False), 'unsupported_scope')
        try:
            return self._locked(load)
        finally:
            self.guard.release()

    def _locked(self, load):
        try:
            self.confirm()
            data = load()
            anchor = digest(data)
            self.confirm()
            result = decode(encode(aliases(*data)).encode())
            self.confirm()
            check(anchor == digest(data), 'stale')
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            code = str(exc)
            if isinstance(exc, KeyError):
                code = 'missing_constraint'
            elif isinstance(exc, OSError):
                code = 'error'
            elif code not in {'unsupported_scope', 'unsupported_version', 'missing_constraint',
                              'revoked', 'cancelled', 'expired', 'stale', 'timeout'}:
                code = 'unverified'
            self.closed = self.closed or code
            raise ValueError(self.closed) from None
        self.closed = 'unsupported_scope'
        return result


def readback(directory, transport, expected, current):
    """The caller keeps its original read lock through the snapshot and handoff."""
    return Comparison(expected, current).read(lambda: read_inputs(directory, transport))


def synthetic():
    # Deterministic test clock for this single public read. No product grant.
    return Snapshot(object(), 1, SEMANTIC, 10, 20, 100)


if __name__ == '__main__':
    scope = synthetic()
    print(encode(readback(Path(sys.argv[1]), Path(sys.argv[2]), scope, lambda: View(scope, 10, 1))))
