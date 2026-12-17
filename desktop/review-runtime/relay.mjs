// The one way out of the Windows review container.
//
// Inside a zero-capability container no socket reaches anything outside it,
// loopback included. This process listens on a loopback port inside the
// container and copies bytes to the one named pipe the host opened for this
// review; the Harness keeps its public configuration and talks HTTP to this
// port. Nothing is parsed, logged or retried here.
//
// Before it serves, it checks the container from inside: every address in
// FUNDS_TRACE_REVIEW_PROBES must stay unreachable, and one request through the
// pipe must come back. The host starts the Harness only after reading both lines:
//   READY {"port":N}
//   CHECK {"probes":[{"host":"127.0.0.1","port":N,"outcome":"timeout","code":null}],"pipe":"HTTP/1.0 405","dns":{"outcome":"error","code":"EACCES"},"resolver":{"outcome":"resolved"}}
// Only the host classifies errors. A local resource failure proves no isolation.
import dns from 'node:dns';
import net from 'node:net';

const pipe = process.env.FUNDS_TRACE_REVIEW_PIPE ?? '';
const LIMIT_MS = 800;

function line(tag, value) {
  process.stdout.write(`${tag} ${JSON.stringify(value)}\n`);
}

function probe({ host, port }) {
  return new Promise((resolve) => {
    const socket = net.connect({ host, port });
    const done = (outcome, code = null) => {
      socket.destroy();
      resolve({ host, port, outcome, code });
    };
    socket.setTimeout(LIMIT_MS, () => done('timeout'));
    socket.once('connect', () => done('connected'));
    socket.once('error', (error) => done('error', error.code ?? null));
  });
}

function throughPipe() {
  return new Promise((resolve) => {
    const socket = net.connect({ path: pipe });
    let head = '';
    const done = (value) => {
      socket.destroy();
      resolve(value);
    };
    socket.setTimeout(5000, () => done('timeout'));
    socket.once('error', (error) => done(`error ${error.code ?? ''}`.trim()));
    socket.once('connect', () => socket.write('GET /mcp HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n'));
    socket.on('data', (chunk) => {
      head += chunk.toString('latin1');
      if (head.includes('\r\n')) done(head.slice(0, head.indexOf('\r\n')).slice(0, 32));
    });
    socket.once('end', () => done('incomplete'));
  });
}

// Name resolution needs the network too; inside the container it must fail.
function resolve(name = 'example.com') {
  return new Promise((done) => {
    const timer = setTimeout(() => done({ outcome: 'timeout' }), LIMIT_MS * 3);
    dns.lookup(name, (error) => {
      clearTimeout(timer);
      done(error ? { outcome: 'error', code: error.code ?? null } : { outcome: 'resolved' });
    });
  });
}

let probes;
try {
  probes = JSON.parse(process.env.FUNDS_TRACE_REVIEW_PROBES ?? '[]');
} catch {
  probes = null;
}
if (!pipe.startsWith('\\\\.\\pipe\\') || !Array.isArray(probes)) {
  line('ERROR', { stage: 'arguments' });
  process.exitCode = 3;
} else {
  const server = net.createServer({ allowHalfOpen: true }, (client) => {
    const upstream = net.connect({ path: pipe, allowHalfOpen: true });
    const close = () => {
      client.destroy();
      upstream.destroy();
    };
    upstream.on('error', close);
    client.on('error', close);
    client.pipe(upstream);
    upstream.pipe(client);
  });
  server.on('error', (error) => {
    line('ERROR', { stage: 'listen', code: error.code ?? null });
    process.exitCode = 3;
    server.close();
  });
  // exclusive: never share the port with another process in the same container.
  server.listen({ host: '127.0.0.1', port: 0, exclusive: true }, async () => {
    line('READY', { port: server.address().port });
    // The resolver control runs after the network lookup: a name from the hosts file shows the resolver
    // itself works, so a not-found answer for the network name is the network being refused.
    const [outcomes, answer, name] = await Promise.all([Promise.all(probes.map(probe)), throughPipe(), resolve()]);
    const resolver = await resolve('localhost');
    line('CHECK', { probes: outcomes, pipe: answer, dns: name, resolver });
  });
}
