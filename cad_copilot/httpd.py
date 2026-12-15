"""An HTTP server that starts at once.

``http.server.HTTPServer.server_bind`` looks up the host name of the address it listens on
(``socket.getfqdn``), which only CGI scripts need. On a computer whose own name does not resolve
quickly (a known problem on macOS) that lookup can take many seconds, once for every server started:
the app's engine, its control server and the MCP endpoint would each start that much later.
"""

from __future__ import annotations

import socketserver
from http.server import ThreadingHTTPServer


class QuickHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port
