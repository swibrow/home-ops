#!/usr/bin/env python3
"""Release gate: check the container images a change introduces.

Renders every app under kubernetes/apps that differs between BASE and HEAD,
diffs the image references, and checks each new image against
.github/release-gate.yaml (minimum age, publisher signatures).

usage: release-gate.py <base-ref> [<head-ref>]   (head defaults to the worktree)
Writes a markdown report to stdout and to $GITHUB_STEP_SUMMARY when set.
The policy is read from BASE, so a change cannot loosen the gate it is judged by.
Exit codes: 0 pass, 1 fail, 10 fail only because images are still cooling.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
APPS = "kubernetes/apps"
ACCEPT = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])
NOW = datetime.now(timezone.utc)


def run(*cmd, cwd=None, check=True):
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True)


def load_policy(base):
    r = run("git", "show", f"{base}:.github/release-gate.yaml", cwd=ROOT, check=False)
    raw = r.stdout if r.returncode == 0 else (ROOT / ".github/release-gate.yaml").read_text()
    policy = json.loads(subprocess.run(["yq", "-o=json", "."], input=raw, capture_output=True,
                                       text=True, check=True).stdout)
    m = re.fullmatch(r"(\d+)([hd])", policy["minimumAge"])
    policy["minimumAge"] = timedelta(**{"hours" if m[2] == "h" else "days": int(m[1])})
    return policy


def changed_apps(base, head):
    diff = ["git", "diff", "--name-only", f"{base}...{head}" if head else base, "--", APPS]
    apps = set()
    for path in run(*diff, cwd=ROOT).stdout.split():
        parts = path.split("/")
        if len(parts) > 5:
            apps.add("/".join(parts[:5]))
    return sorted(apps)


def render_images(tree, app):
    if not (tree / app / "kustomization.yaml").exists():
        return set(), None
    r = run("kustomize", "build", "--enable-helm", "--load-restrictor=LoadRestrictionsNone",
            str(tree / app), check=False)
    if r.returncode:
        return set(), r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "render failed"
    docs = json.loads(subprocess.run(["yq", "-o=json", "-I=0", "ea", "[.]", "-"], input=r.stdout,
                                     capture_output=True, text=True, check=True).stdout)
    images = set()

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if k in ("image", "imageName") and isinstance(v, str) and re.search(r"[:/@]", v):
                    images.add(v.strip())
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(docs)
    return images, None


def parse_ref(ref):
    name, digest = (ref.split("@", 1) + [None])[:2]
    tag = None
    if ":" in name.rsplit("/", 1)[-1]:
        name, tag = name.rsplit(":", 1)
    first = name.split("/", 1)[0]
    if "/" not in name or not re.search(r"[.:]", first) and first != "localhost":
        name = "docker.io/" + (name if "/" in name else "library/" + name)
    registry, repo = name.split("/", 1)
    return {"ref": ref, "name": name, "registry": registry, "repo": repo,
            "tag": tag or (None if digest else "latest"), "digest": digest}


class Registry:
    def __init__(self):
        self.tokens = {}

    def _host(self, registry):
        return "registry-1.docker.io" if registry == "docker.io" else registry

    def get(self, img, path, head=False):
        url = f"https://{self._host(img['registry'])}/v2/{img['repo']}/{path}"
        key = (img["registry"], img["repo"])
        for _ in range(2):
            req = urllib.request.Request(url, method="HEAD" if head else "GET",
                                         headers={"Accept": ACCEPT})
            if key in self.tokens:
                req.add_header("Authorization", f"Bearer {self.tokens[key]}")
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return resp.headers, (None if head else resp.read())
            except urllib.error.HTTPError as e:
                if e.code != 401 or key in self.tokens:
                    raise
                self.tokens[key] = self._token(e.headers.get("WWW-Authenticate", ""))
        raise RuntimeError("unauthorized")

    @staticmethod
    def _token(challenge):
        params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
        query = urllib.parse.urlencode({k: v for k, v in params.items() if k in ("service", "scope")})
        with urllib.request.urlopen(f"{params['realm']}?{query}", timeout=30) as resp:
            body = json.load(resp)
        return body.get("token") or body.get("access_token")

    def digest(self, img):
        if img["digest"]:
            return img["digest"]
        headers, _ = self.get(img, f"manifests/{img['tag']}", head=True)
        return headers["Docker-Content-Digest"]

    def config(self, img, digest):
        _, body = self.get(img, f"manifests/{digest}")
        manifest = json.loads(body)
        if "manifests" in manifest:
            platforms = [m for m in manifest["manifests"]
                         if m.get("platform", {}).get("os") == "linux"
                         and m.get("platform", {}).get("architecture") in ("amd64", "arm64")]
            if not platforms:
                return {}
            _, body = self.get(img, f"manifests/{platforms[0]['digest']}")
            manifest = json.loads(body)
        _, body = self.get(img, f"blobs/{manifest['config']['digest']}")
        return json.loads(body)


def parse_time(value):
    if not value:
        return None
    t = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return t if t.year > 2000 else None


def docker_hub_pushed(img):
    if img["registry"] != "docker.io" or not img["tag"]:
        return None
    ns, repo = img["repo"].split("/", 1)
    url = f"https://hub.docker.com/v2/namespaces/{ns}/repositories/{repo}/tags/{img['tag']}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            return parse_time(json.load(resp).get("tag_last_pushed"))
    except urllib.error.HTTPError:
        return None


def github_release(source, tag):
    m = re.match(r"https?://github\.com/([^/]+/[^/#?]+?)(?:\.git)?/?$", source or "")
    if not m or not tag:
        return None
    for candidate in dict.fromkeys([tag, f"v{tag}", tag.removeprefix("v")]):
        r = run("gh", "api", f"repos/{m[1]}/releases/tags/{candidate}", "--jq", ".published_at",
                check=False)
        if r.returncode == 0 and r.stdout.strip():
            return parse_time(r.stdout.strip())
    return None


def verify(publisher, img, digest):
    if publisher.get("cosignIdentity"):
        return verify_cosign(publisher, img, digest)
    cmd = ["gh", "attestation", "verify", f"oci://{img['name']}@{digest}",
           "--owner", publisher["owner"], "--format", "json"]
    for key, flag in (("signerWorkflow", "--signer-workflow"), ("signerRepo", "--signer-repo"),
                      ("predicateType", "--predicate-type")):
        if publisher.get(key):
            cmd += [flag, publisher[key]]
    if publisher.get("bundleFromOci"):
        cmd.append("--bundle-from-oci")
    r = run(*cmd, check=False)
    if r.returncode:
        return None, (r.stderr or r.stdout).strip().splitlines()[-1]
    stamps = [parse_time(t["timestamp"]) for a in json.loads(r.stdout)
              for t in a["verificationResult"].get("verifiedTimestamps", [])]
    stamps = [t for t in stamps if t]
    return (min(stamps) if stamps else None), None


def verify_cosign(publisher, img, digest):
    if not shutil.which("cosign"):
        return None, "cosign is not installed"
    r = run("cosign", "verify", f"{img['name']}@{digest}",
            "--certificate-identity-regexp", publisher["cosignIdentity"],
            "--certificate-oidc-issuer", publisher.get("issuer", "https://token.actions.githubusercontent.com"),
            "--output", "json", check=False)
    if r.returncode:
        return None, (r.stderr or r.stdout).strip().splitlines()[-1]
    stamps = []
    for sig in json.loads(r.stdout):
        t = (((sig.get("optional") or {}).get("Bundle") or {}).get("Payload") or {}).get("integratedTime")
        if t:
            stamps.append(datetime.fromtimestamp(t, timezone.utc))
    return (min(stamps) if stamps else None), None


def check(img, policy, registry):
    out = {"image": img["ref"], "status": "pass", "age": "-", "source": "-", "notes": []}
    first_party = any(img["name"].startswith(p) for p in policy.get("firstParty", []))
    publisher = next((p for p in policy.get("publishers", []) if re.search(p["match"], img["name"])), None)
    if first_party:
        out["notes"].append("first party: no cooldown")
        if not publisher:
            return out
    try:
        digest = registry.digest(img)
    except Exception as e:
        out.update(status="fail", notes=[f"cannot resolve digest: {e}"])
        return out
    if not img["digest"]:
        out["notes"].append("not pinned by digest")

    released, source = None, None
    if publisher:
        who = publisher.get("owner") or publisher["match"]
        released, err = verify(publisher, img, digest)
        if err:
            out.update(status="fail")
            out["notes"].append(f"signature required ({who}): {err}")
            return out
        out["notes"].append(f"signature verified ({who})")
        source = "signature" if released else None
    if first_party:
        return out

    if not released:
        released, source = docker_hub_pushed(img), "docker hub push"
    config = {}
    if not released:
        try:
            config = registry.config(img, digest)
        except Exception as e:
            out["notes"].append(f"cannot read image config: {e}")
        labels = (config.get("config") or {}).get("Labels") or {}
        repo = labels.get("org.opencontainers.image.source") or next(
            (s["source"] for s in policy.get("sources", []) if re.search(s["match"], img["name"])), None)
        released = github_release(repo, img["tag"])
        source = "github release"
    if not released:
        released, source = parse_time(config.get("created")), "image created (weak)"
    if not released:
        out.update(status="fail")
        out["notes"].append("no release timestamp found")
        return out

    age = NOW - released
    out["age"] = f"{age.days}d {age.seconds // 3600}h"
    out["source"] = source
    if age < policy["minimumAge"]:
        out["status"] = "cooling"
        out["notes"].append(f"released {released:%Y-%m-%d %H:%M}Z, eligible "
                            f"{released + policy['minimumAge']:%Y-%m-%d %H:%M}Z")
    return out


def worktree(ref):
    path = Path(tempfile.mkdtemp(prefix="release-gate-"))
    run("git", "worktree", "add", "--detach", str(path), ref, cwd=ROOT)
    return path


def main():
    base = sys.argv[1]
    head = sys.argv[2] if len(sys.argv) > 2 else None
    policy = load_policy(base)
    apps = changed_apps(base, head)
    base_tree = worktree(run("git", "merge-base", base, head or "HEAD", cwd=ROOT).stdout.strip())
    head_tree = worktree(head) if head else ROOT
    try:
        before, after, errors = set(), {}, []
        for app in apps:
            imgs, _ = render_images(base_tree, app)
            before |= imgs
            imgs, err = render_images(head_tree, app)
            if err:
                errors.append((app, err))
            for i in imgs:
                after.setdefault(i, app)
    finally:
        for tree in {base_tree, head_tree} - {ROOT}:
            run("git", "worktree", "remove", "--force", str(tree), cwd=ROOT, check=False)

    registry = Registry()
    results = [dict(check(parse_ref(i), policy, registry), app=after[i])
               for i in sorted(set(after) - before)]

    lines = ["## Release gate", ""]
    if not results and not errors:
        lines.append(f"No new images in {len(apps)} changed app(s).")
    for app, err in errors:
        lines.append(f"- :x: `{app}` failed to render: `{err}`")
    if results:
        icon = {"pass": ":white_check_mark:", "cooling": ":hourglass:", "fail": ":x:"}
        lines += ["", f"Minimum age {policy['minimumAge'].days}d.", "",
                  "| | image | app | age | age source | notes |", "|---|---|---|---|---|---|"]
        for r in results:
            lines.append(f"| {icon[r['status']]} | `{r['image']}` | {r['app'].split('/', 3)[-1]} "
                         f"| {r['age']} | {r['source']} | {'; '.join(r['notes'])} |")
    report = "\n".join(lines) + "\n"
    print(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(report)

    statuses = {r["status"] for r in results}
    if errors or "fail" in statuses:
        return 1
    return 10 if "cooling" in statuses else 0


if __name__ == "__main__":
    sys.exit(main())
