"""A web server for this Mac only."""
import socketserver
from http.server import ThreadingHTTPServer


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128      # Python's own has room for 5 that wait. When more arrive at once, as when agents start together, macOS cuts some of them off

    def server_bind(self):
        """Python's own also asks the network for this computer's name, which nothing here uses. Where nobody answers, the start would wait half a minute for it."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
