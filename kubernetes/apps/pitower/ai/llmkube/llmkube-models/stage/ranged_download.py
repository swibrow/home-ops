"""Download one Hugging Face file over parallel HTTP range requests.

The Xet CDN caps each connection at ~5 MB/s and throttles hf download, while
64 parallel ranges reached ~50 MB/s on a laptop link. Finished chunks are recorded next to the
partial file, so a restarted pod resumes instead of starting over.

Usage: ranged_download.py <repo> <file> <dest_dir>
"""

import os
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

CHUNK = 32 * 1024 * 1024
WORKERS = 64

repo, name, dest_dir = sys.argv[1:4]
headers = {"Authorization": f"Bearer {os.environ['HF_TOKEN']}"}
url = f"https://huggingface.co/{repo}/resolve/main/{name}"
final = os.path.join(dest_dir, name)
part = final + ".part"
done_log = final + ".done"

if os.path.exists(final):
    print(f"{final} already present")
    sys.exit(0)

head = urllib.request.urlopen(urllib.request.Request(url, headers={**headers, "Range": "bytes=0-0"}))
size = int(head.headers["Content-Range"].rsplit("/", 1)[1])

os.makedirs(dest_dir, exist_ok=True)
with open(part, "ab") as f:
    f.truncate(size)
done = set()
if os.path.exists(done_log):
    done = {int(line) for line in open(done_log) if line.strip()}

offsets = [o for o in range(0, size, CHUNK) if o not in done]
print(f"{name}: {size} bytes, {len(offsets)} of {-(-size // CHUNK)} chunks to fetch", flush=True)

fd = os.open(part, os.O_WRONLY)


def fetch(offset):
    end = min(offset + CHUNK, size) - 1
    for attempt in range(30):
        try:
            req = urllib.request.Request(url, headers={**headers, "Range": f"bytes={offset}-{end}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if len(data) != end - offset + 1:
                raise IOError(f"short read {len(data)}")
            os.pwrite(fd, data, offset)
            return offset
        except Exception as e:
            print(f"chunk {offset}: {e}, retry {attempt + 1}", flush=True)
            time.sleep(min(60, 2**attempt))
    raise RuntimeError(f"chunk {offset} failed")


start = time.time()
fetched = 0
total = -(-size // CHUNK)
with ThreadPoolExecutor(WORKERS) as pool, open(done_log, "a") as log:
    for n, future in enumerate(as_completed([pool.submit(fetch, o) for o in offsets]), len(done) + 1):
        offset = future.result()
        log.write(f"{offset}\n")
        log.flush()
        fetched += min(CHUNK, size - offset)
        if n % 16 == 0 or n == total:
            rate = fetched / (time.time() - start) / 1e6
            print(f"{n}/{total} chunks, {rate:.1f} MB/s", flush=True)

os.fsync(fd)
os.close(fd)
os.rename(part, final)
os.remove(done_log)
print(f"{final} complete", flush=True)
