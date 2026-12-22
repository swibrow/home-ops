import hashlib
import io
import os
import tarfile
import urllib.request

VERSION = "1.19.5"
SHA512 = (
    "8b5aa1ed5a282c630bf715fab9df77cb4240f23ff568f7836112a3b26617ac95"
    "f54e32161e004132411b1093d9b61a566ec260fff5df06047a29befe34f68989"
)
URL = f"https://registry.npmjs.org/opencode-linux-x64/-/opencode-linux-x64-{VERSION}.tgz"

with urllib.request.urlopen(URL, timeout=120) as response:
    archive = response.read()
if hashlib.sha512(archive).hexdigest() != SHA512:
    raise SystemExit("opencode: checksum mismatch")
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
    binary = tar.extractfile("package/bin/opencode").read()
with open("/opt/opencode/opencode", "wb") as out:
    out.write(binary)
os.chmod("/opt/opencode/opencode", 0o755)
