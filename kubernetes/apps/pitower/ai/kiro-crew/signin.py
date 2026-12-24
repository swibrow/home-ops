import ipaddress
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SITE = "https://crew.wibrow.dev/"


def from_this_pod(peer, local):
    return peer == local or ipaddress.ip_address(peer).is_loopback


def sign_in_link():
    result = subprocess.run(
        ["kirocrew", "token", "--ttl", "20h"],
        capture_output=True, text=True, timeout=30, check=True,
    )
    return re.search(re.escape(SITE) + r"\?token=\S+", result.stdout).group()


class SignIn(BaseHTTPRequestHandler):
    timeout = 10

    def do_GET(self):
        # Agents share this pod's network, and a link would make them the owner.
        if from_this_pod(self.client_address[0], self.connection.getsockname()[0]):
            self.send_error(403)
            return
        try:
            link = sign_in_link()
        except (subprocess.SubprocessError, AttributeError):
            self.send_error(503, "Kiro Crew is not ready")
            return
        self.send_response(302)
        self.send_header("Location", link)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8081), SignIn).serve_forever()
