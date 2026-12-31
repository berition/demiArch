#!/usr/bin/python3
"""Serve the themed new-tab page on the loopback socket that systemd passes in."""
import os
import socket
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROUTES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/gradient.css": ("gradient.css", "text/css; charset=utf-8"),
}


class Handler(BaseHTTPRequestHandler):
    timeout = 5

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def respond(self, code, body, content_type="text/plain; charset=utf-8", allow=False):
        self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if allow:
            self.send_header("Allow", "GET, HEAD")
        self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def parse_request(self):
        if not super().parse_request():
            return False
        # Match the request target as sent; BaseHTTPRequestHandler normalizes some paths.
        words = self.raw_requestline.decode("iso-8859-1").split()
        self.raw_target = words[1] if len(words) > 1 else ""
        if self.command not in ("GET", "HEAD"):
            self.respond(405, b"Method Not Allowed\n", allow=True)
            return False
        return True

    def do_GET(self):
        route = ROUTES.get(self.raw_target)
        if route is None:
            self.respond(404, b"Not Found\n")
            return
        try:
            with open(os.path.join(self.server.directory, route[0]), "rb") as f:
                body = f.read()
        except OSError:
            self.respond(404, b"Not Found\n")
            return
        self.respond(200, body, route[1])

    do_HEAD = do_GET

    def handle_expect_100(self):
        return True

    def log_message(self, format, *args):
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, sock, directory):
        address = sock.getsockname()
        if sock.family != socket.AF_INET or sock.type != socket.SOCK_STREAM or address[0] != "127.0.0.1":
            raise ValueError("the new-tab server requires a 127.0.0.1 stream socket")
        if not sock.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN):
            raise ValueError("the new-tab server requires a listening socket")
        super().__init__(address, Handler, bind_and_activate=False)
        self.socket.close()
        self.socket = sock
        self.server_name, self.server_port = address[0], address[1]
        self.directory = directory


def main():
    if len(sys.argv) != 2:
        print("usage: demiarch-newtab-server DIRECTORY", file=sys.stderr)
        return 2
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        print("demiarch-newtab-server: start it through demiarch-newtab.socket", file=sys.stderr)
        return 2
    for name in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        os.environ.pop(name, None)
    sock = socket.socket(fileno=3)
    with Server(sock, sys.argv[1]) as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
