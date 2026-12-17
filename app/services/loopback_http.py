"""The loopback HTTP server the product's local relays and gateways use."""
from http.server import ThreadingHTTPServer
import socketserver


class LoopbackHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse name lookup of its address.

    HTTPServer.server_bind asks socket.getfqdn for the host's name: a DNS PTR query for 127.0.0.1 that leaves
    the machine (and can be slow). These servers only ever listen on loopback, so the TCP bind (with the
    class's address reuse) is all they need."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]
