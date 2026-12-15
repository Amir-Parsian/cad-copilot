"""What the app's HTTP servers share: a server that starts at once, and a refusal that arrives.

``http.server.HTTPServer.server_bind`` looks up the host name of the address it listens on
(``socket.getfqdn``), which only CGI scripts need. On a computer whose own name does not resolve
quickly (a known problem on macOS) that lookup can take many seconds, once for every server started:
the app's engine, its control server and the MCP endpoint would each start that much later.
"""

from __future__ import annotations

import socket
import socketserver
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# after a refusal: how long, and how much, a client may go on sending before the connection closes
LINGER_SECONDS, LINGER_PAUSE, LINGER_BYTES = 2.0, 0.5, 64 * 1024 * 1024


class QuickHTTPServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def let_the_client_finish(handler: BaseHTTPRequestHandler) -> None:
    """Call after answering a request whose body may not have been read (a refusal: wrong origin, no
    token, too large). It says that the answer is complete, then takes what the client is still sending,
    for a moment. Closing a connection that holds unread data resets it, and the client (Windows above
    all) then reports a broken connection instead of the answer."""
    try:
        if not (int(handler.headers.get("Content-Length") or 0) > 0 or handler.headers.get("Transfer-Encoding")):
            return
        handler.wfile.flush()
        sock = handler.connection
        sock.shutdown(socket.SHUT_WR)
        sock.settimeout(LINGER_PAUSE)
        deadline, left = time.monotonic() + LINGER_SECONDS, LINGER_BYTES
        while left > 0 and time.monotonic() < deadline:
            chunk = sock.recv(min(65536, left))
            if not chunk:
                break
            left -= len(chunk)
    except (OSError, ValueError):
        pass
