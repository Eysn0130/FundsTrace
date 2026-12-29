"""Exercise the authenticated CLI's Linux fetch transport without a model or SDK response.

The HTTP status server emits no content and has no inference routes. A short
budget must cut off a delayed header and a valid budget must permit it.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import subprocess
from threading import Thread
import time

from . import linux_pins as pins
from .engine import require
from .linux_review import BUDGET, GUARD, dsh, wire

CYCLE = """
const net = require('node:net')
const url = 'http://127.0.0.1:' + process.env.FUNDS_TRACE_REVIEW_GATE
for (const run of [
  () => net.connect({path: '/dev/null'}),
  () => net.createServer().listen(0),
  () => net.connect(0, '127.0.0.1')
]) {
  let blocked = false
  try { run() } catch (e) { blocked = e.message === 'outside the review gate' }
  if (!blocked) throw Error('missing network denial')
}
fetch(url + '/status', { redirect: 'error' }).then(async response => {
  if (response.status !== 204 || (await response.text()) !== '') throw Error('unexpected status')
  console.log('empty')
}).catch(error => { console.log(error.cause?.code || 'failed') })
"""


class Status(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/status":
            self.send_error(404)
            return
        time.sleep(2.4)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args):
        pass


def main():
    pins.full_tree()
    with ThreadingHTTPServer(("127.0.0.1", 0), Status) as endpoint:
        thread = Thread(target=endpoint.serve_forever, daemon=True)
        thread.start()
        try:
            for budget, expected in [(0,None), (wire.DECISION_SECONDS*1000+1, None),
                                     (500,"UND_ERR_HEADERS_TIMEOUT"), (6000,"empty")]:
                command = [pins.NODE, "--permission", "--allow-addons", "--no-global-search-paths",
                           "--allow-fs-read="+str(pins.TREE), "--allow-fs-read="+str(GUARD),
                           "--allow-fs-read="+str(BUDGET), "--require", GUARD, "--require", BUDGET,
                           "-e", CYCLE, pins.TREE / dsh.CLI]
                result = subprocess.run(command, capture_output=True, text=True, timeout=25, cwd=pins.TREE,
                                        env=dict(FUNDS_TRACE_REVIEW_GATE=str(endpoint.server_port),
                                                 FUNDS_TRACE_REVIEW_MS=str(budget)))
                if expected is None:
                    require(result.returncode and "Error: invalid review budget" in result.stderr, "bad budget")
                else:
                    require(not result.returncode and result.stdout.strip() == expected,
                            f"transport {budget} returned {result.stdout[:48]} {result.stderr[-500:]}")
                print(budget, expected or "rejected")
        finally:
            endpoint.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
