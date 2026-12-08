---
name: cluster-triage
description: Find and diagnose what is broken in the pitower Kubernetes cluster - failing pods (CrashLoopBackOff, ImagePullBackOff, Pending, OOMKilled, Error), unhealthy or out-of-sync ArgoCD apps, firing alerts, warning events, node pressure - using kubectl plus VictoriaLogs, VictoriaMetrics/Prometheus and Alertmanager, then propose a GitOps fix. Use when the user says "triage the cluster", "what's broken", "why is X failing", "X is down", "X is not running", "X keeps crashing", "I got an alert", "alerts are firing", "check the cluster", "is the cluster overloaded", or after a deploy fails.
argument-hint: [optional namespace, app, or alert name]
---

# Cluster triage

Find what is broken, prove why, propose a fix. Read freely; change nothing live without approval.

## Rules

- Every `kubectl` call gets `--context=admin@pitower` (the default context points at work clusters). Use a function: `k() { kubectl --context=admin@pitower "$@"; }`.
- GitOps only. Fixes are edits under `kubernetes/apps/...`, committed and synced by ArgoCD. Never `kubectl apply`/`edit`/`patch` a managed resource. One-off work is a Job in git.
- Needs explicit approval: deleting pods, `rollout restart`, `scale`, `drain`/`cordon`, removing finalizers, anything on a node, and committing.
- ArgoCD Applications: always `applications.argoproj.io` (the short name `app` hits pantry's CRD). The `argocd` CLI is not logged in; use kubectl.
- Don't stash the user's WIP; verify in narrower ways.

## Phase 1: inventory

Run in parallel. If the user named a namespace, app or alert, scope everything to it.

```sh
k get pods -A -o wide | awk 'NR==1 || ($4 != "Running" && $4 != "Completed") || $5+0 > 5'
k get events -A --field-selector type=Warning --sort-by=.lastTimestamp | tail -40
k get nodes -o wide; k top nodes
k -n argocd get applications.argoproj.io --no-headers | awk '$2 != "Synced" || ($3 != "Healthy" && $3 != "Suspended")'
k get --raw '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-alertmanager:9093/proxy/api/v2/alerts?active=true&silenced=false' \
  | jq -r '.[] | "tier=\(.labels.tier) \(.labels.alertname) ns=\(.labels.namespace // "-") \(.labels.pod // .labels.node // "") : \(.annotations.summary // .annotations.description // "" | .[0:140])"' | sort
```

Group findings by root cause before diagnosing: many pods on one node, or many apps failing the same way (a webhook down, an ESO store failing), are one problem.

## Phase 2: diagnose

Only what the symptom needs:

| Symptom | Look at |
|---|---|
| CrashLoopBackOff / Error | `k describe pod`, `k logs --previous`, exit code and `lastState.terminated.reason` |
| OOMKilled | Memory working set history (Phase 3). The fix is a request change or removing a `limit` (house rule: requests only), not a bigger limit |
| ImagePullBackOff | exact registry error in `describe`; does the tag exist (`skopeo list-tags docker://<repo>`)? amd64-only image on an arm64 node (worker-08..10)? |
| Pending | Events: untolerated taint (worker-04 `dedicated=media-home`, ai-01 `dedicated=gpu`), insufficient resources, unbound PVC, volume node affinity to a node that's down |
| CreateContainerConfigError | missing Secret/ConfigMap: `k get externalsecret -n <ns>`, then its status and the Infisical path `/<category>/<app>/<KEY>` |
| Init:Error on a kopiur mover | uid mismatch: mover runs as 2000 and can only read files that uid owns (see `dev/forgejo` override) |
| Evicted / node pressure | `k describe node`: MemoryPressure/DiskPressure; who uses it (Phase 3) |
| CronJob failing | `k get jobs -n <ns> --sort-by=.status.startTime`, logs of the newest failed pod |
| Argo OutOfSync / Unknown / Degraded | `.status.conditions`, `.status.operationState.message`, and resources not Synced/Healthy in `.status.resources`. `ComparisonError` after a webhook outage needs a hard refresh (`argocd.argoproj.io/refresh=hard`), a normal one reuses the cache |
| Alert with no failing pod | read the alert's expression in the rule, then query it (Phase 3) |

For a node that is down or flapping, check Talos read-only: `talosctl -n <ip> dmesg | tail`, `talosctl -n <ip> services`. Node IPs: worker-01..10 = `10.20.10.1`..`10`, ai-01 = `10.20.10.11`.

## Phase 3: history (logs and metrics)

Reach these through the kube API service proxy; no port-forward needed. URL-encode queries with jq.

```sh
enc() { jq -rn --arg q "$1" '$q|@uri'; }
logs() { k get --raw "/api/v1/namespaces/monitoring/services/victoria-logs:9428/proxy/select/logsql/query?limit=${2:-50}&query=$(enc "$1")"; }
prom() { k get --raw "/api/v1/namespaces/monitoring/services/victoria-metrics-server:8428/proxy/api/v1/query?query=$(enc "$1")" | jq -c '.data.result[] | {m: .metric, v: .value[1]}'; }
```

- Logs (VictoriaLogs, LogsQL; stream fields `kubernetes_namespace_name`, `kubernetes_pod_name`, `kubernetes_container_name`):
  - `logs '_time:1h {kubernetes_namespace_name="ai", kubernetes_pod_name=~"litellm.*"} error'`
  - error counts per pod: `logs '_time:1h {kubernetes_namespace_name="ai"} error | stats by (kubernetes_pod_name) count() hits | sort by (hits desc) | limit 10'`
- Metrics (VictoriaMetrics, PromQL; Prometheus is the same API at `kube-prometheus-stack-prometheus:9090`):
  - OOM kills: `kube_pod_container_status_last_terminated_reason{reason="OOMKilled"} == 1`
  - memory peak: `max_over_time(container_memory_working_set_bytes{namespace="<ns>",container!=""}[24h])`
  - node memory free: `node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes`
  - restarts: `increase(kube_pod_container_status_restarts_total[1h]) > 0`

Back any resource change with a number from here (for example "24h peak 410Mi, request 128Mi").

## Phase 4: tie to git

1. App dir is `kubernetes/apps/pitower/<category>/<app>/` for Argo app `pitower-<category>-<app>`.
2. `git log --oneline -10 -- <dir>`: a regression usually matches the latest commit there (often Renovate).
3. Chart-rendered CRDs missing: `includeCRDs: true` on the `helmCharts` entry. Change charts through values, not kustomize patches.

## Phase 5: report and fix

Lead with one line: "N problems: X pods in Y namespaces, Z Argo apps, A alerts firing." Then per root cause:

```
[ns/name] symptom
Root cause: one line
Evidence: the log line / event / query result that proves it
Fix: file to change, or the command to run
Risk: safe (git edit) | needs approval | destructive
```

You may edit repo files and show the diff without asking. Commit (straight to `main`, explicit paths only) and push when the user approves, then wait for the Application to show Synced and Healthy and re-check the symptom. If it still fails, go back to Phase 2 with the new state; stop after two rounds and report.

Disruptive work (draining, rebooting, storage changes) needs an Alertmanager silence first; see "Alert Silences" in AGENTS.md. Expire it when done and say so.
