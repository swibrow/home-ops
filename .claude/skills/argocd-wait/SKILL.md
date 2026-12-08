---
name: argocd-wait
description: After pushing to main, wait for the affected ArgoCD apps on pitower to sync the new commit and go Healthy, and report exactly what failed if they don't. Use instead of hand-written sleep/poll loops whenever you've pushed a change and need to know it landed, or when the user says "wait for argo", "is it synced", "did it deploy", "watch the rollout", "check the sync".
argument-hint: [app names or app dirs]
---

# Wait for ArgoCD

Don't write `sleep`/`until` loops against ArgoCD. Run:

```sh
scripts/argocd-wait.sh                        # apps changed by the last commit on origin/main
scripts/argocd-wait.sh pitower-ai-litellm     # by Application name
scripts/argocd-wait.sh kubernetes/apps/pitower/ai/litellm   # or by app dir
scripts/argocd-wait.sh -t 900 -r <sha> ...    # longer timeout (default 300s), specific commit
```

It fetches `origin/main` and waits until each app's synced revision is that commit (or newer), sync is `Synced`, health is `Healthy`, and no operation is still running. It exits 0 when all are done. On a failed sync, `Degraded` health or the timeout, it exits 1 and prints each unfinished app's conditions, the failed operation message, every out-of-sync or unhealthy resource, and the non-running pods in its namespace.

Behaviour worth knowing:

- A GitHub webhook triggers the sync on push; the fallback poll is 30 minutes. If an app is still on an older revision after 60s, the script requests one hard refresh (`argocd.argoproj.io/refresh=hard`). A normal refresh reuses a cached failed comparison, so it would not help.
- With no arguments it maps the files changed in the commit to apps, so a commit that touches `kubernetes/apps/pitower/<category>/<app>/...` waits on `pitower-<category>-<app>`. Changes outside app dirs (Talos, Terraform, docs) have no app; pass names explicitly or skip the wait.
- A brand-new app dir has no Application until the ApplicationSet generates it; the script keeps waiting for it to appear.
- Apps whose files didn't change still count as done once they report the new revision; there's no sync operation for them.
- Large apps (kube-prometheus-stack, rook-ceph, anything with big CRDs or slow rollouts) can need `-t 900`.

Run it in the foreground with a Bash timeout above the script's `-t`, and tell the user which apps you're waiting on. Outside the script, always fully qualify the resource as `applications.argoproj.io`: on pitower the short name `app` resolves to pantry's CRD and returns NotFound. The `argocd` CLI has no login configured; use kubectl.

When it fails, read its output first, then continue with the `cluster-triage` skill scoped to that app's namespace. Fix through git; don't `kubectl apply`/`patch` around ArgoCD.
