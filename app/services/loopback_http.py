"""The loopback HTTP server the product's local relays and gateways use."""
from http.server import ThreadingHTTPServer
import socket


class LoopbackHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the reverse name lookup of its address.

    The standard server_bind asks socket.getfqdn for the host's name: a DNS PTR query for 127.0.0.1 that
    leaves the machine (and can be slow). These servers only ever listen on loopback."""

    def server_bind(self):
        socket.socket.bind(self.socket, self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name, self.server_port = self.server_address[0], self.server_address[1]
