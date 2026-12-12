---
title: Release Gate
---

# Release Gate

Every change that puts a new container image into the cluster passes a gate before it merges.
ArgoCD syncs `main` automatically, so merging is releasing: the gate sits on the pull request.

## Layers

| Layer | Where | What it stops |
|---|---|---|
| Cooldown in Renovate | `.renovate/cooldown.json5` | Releases younger than 3 days never become PRs (Docker Hub, Helm repos, GitHub only) |
| Digest pinning | `.renovate/cooldown.json5` | A re-pushed tag changing what runs |
| Release Gate check | `.github/workflows/release-gate.yaml` | New images younger than 3 days on any registry; unsigned images from publishers that always sign |
| Provenance of own images | `.github/workflows/build-docker-images.yaml` | Images in `docker/` get a SLSA provenance attestation the gate verifies |
| Admission audit | `kubernetes/apps/pitower/security/kyverno` | Reports (does not block) running pods whose images lack their publisher's signature, or use `latest` or no tag |

Renovate only knows release dates for Docker Hub, Helm repositories and GitHub. GHCR, Quay and ECR
publish none, so Renovate raises those updates at once (`minimumReleaseAgeBehaviour:
timestamp-optional`) and the Release Gate check holds them instead.

## How the check works

`scripts/release-gate.py` renders every app under `kubernetes/apps` that the PR touches, at the
merge base and at the PR head, and checks each image that only the head has. The script and its policy are taken from the base branch, so a PR cannot loosen
the gate it is judged by:

1. **Publisher signature.** If the image matches a `publishers` entry in
   `.github/release-gate.yaml`, `gh attestation verify` must accept its signature or attestation
   from the listed owner and workflow. A failure blocks the PR.
2. **Age.** The release time comes from the most trustworthy source available: the verified
   signature's transparency-log timestamp, the Docker Hub push time, the GitHub release of the
   image's `org.opencontainers.image.source` repository (or, for images without that label, the
   repository a `sources` entry in `.github/release-gate.yaml` maps it to), and last the image's own `created` field
   (marked *weak*: the publisher sets it). Younger than `minimumAge` means *cooling*.
3. **First party.** `ghcr.io/swibrow/` and `ghcr.io/cloudsnacks/` skip the cooldown.

Run it locally against any range:

```sh
python3 scripts/release-gate.py origin/main HEAD
```

## Outcomes

- **Cooling** (exit code 10): the check fails and the PR gets the `release-gate/cooling` label. A scheduled run
  every 6 hours re-runs those checks, so the PR turns green and automerges once the cooldown is over.
- **Fail**: a missing or wrong signature, an unresolvable image, no release time at all, or an app
  that no longer renders.
- **Override**: add the label `release-gate/override` to waive the gate, for example for an urgent
  security fix. Only people with write access can label.

## Adding a publisher

Find the signer with `gh attestation verify oci://<image>@<digest> --owner <org> --format json`
(add `--bundle-from-oci --predicate-type https://sigstore.dev/cosign/sign/v1` for images signed
with cosign 3), then add an entry with the narrowest `signerWorkflow` or `signerRepo` that matches.
Only list publishers that sign every release, or their next unsigned release blocks the PR.

> [!NOTE]
> Images signed in the older cosign format (`.sig` tags, such as external-secrets and the
> OpenTelemetry operator) cannot be checked with `gh` and are not listed yet.

## Admission audit

Kyverno runs the signed publishers that use public Sigstore as `ImageValidatingPolicy` objects and
an untagged/`latest` check as a `ValidatingPolicy`, all in `Audit` mode with `failurePolicy: Ignore`.
It never blocks or rewrites a pod. Read the findings with:

```sh
kubectl get policyreports -A -o wide
```

It covers what bypasses git (a `kubectl apply`, a tag re-pushed upstream). Kyverno skips its own
namespace (`security`) and `kube-system`, and an attacker with cluster-admin can delete the
policies, so it is a tripwire, not a lock.

## Secrets and environments

A workflow pushed to any branch can read repository-level secrets, which is how the 2026-08
Shai-Hulud worm dumped secrets from fake Dependabot branches. So:

- **`production`** environment: deployment branch `main` only. Terraform applies, `terraform-unifi`
  on push or dispatch, and the HA sync run in it; `HA_TOKEN` and `HA_SYNC_APP_PRIVATE_KEY` live
  there. Its `AWS_ROLE_ARN` variable is the admin role `pitower-oidc`, which trusts only
  `repo:swibrow/home-ops:environment:production`.
- **`pr-plan`** environment: any branch. Its `AWS_ROLE_ARN` is `pitower-oidc-plan`
  (`ReadOnlyAccess` plus the state lockfile), used by PR plans.
- **Repository level**: only `AGE_SECRET_KEY`, because `talos-diff` and the UniFi plan need it on PRs.

A job on another branch that asks for `production` fails with "not allowed to deploy to production".
