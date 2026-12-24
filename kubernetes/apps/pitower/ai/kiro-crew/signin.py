import ipaddress
import re
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SITE = "https://crew.wibrow.dev/"
PODS = ipaddress.ip_network("10.244.0.0/16")


def from_another_pod(peer, local):
    return peer != local and ipaddress.ip_address(peer) in PODS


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
        # Through the Service they arrive from Cilium's 169.254.42.1, so allow only
        # other pods; the NetworkPolicy narrows those to the internal gateway.
        if not from_another_pod(self.client_address[0], self.connection.getsockname()[0]):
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
