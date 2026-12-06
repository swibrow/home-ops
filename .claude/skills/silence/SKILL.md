---
name: silence
description: Add, list, extend and expire Alertmanager silences around disruptive work on pitower (node shutdown, drain or reboot, Talos/Kubernetes/Cilium upgrades, storage or network changes). Silences the node's own alerts and the collateral ones that carry no node label, and only expires once nothing silenced or pending remains. Use when the user says "silence alerts", "silence worker-NN", "expire the silence", "unsilence", or before/after taking a node down.
argument-hint: add <node|namespace|cluster> [target] [duration] | list | extend | expire
allowed-tools: Bash(kubectl *), Bash(jq *), Bash(talosctl *)
---

# Alertmanager silences

Alertmanager runs in `monitoring/alertmanager-kube-prometheus-stack-0`; amtool runs inside it. Always use `--context=admin@pitower`.

```sh
am() { kubectl --context=admin@pitower -n monitoring exec alertmanager-kube-prometheus-stack-0 -c alertmanager -- amtool --alertmanager.url=http://localhost:9093 "$@"; }
prom() { kubectl --context=admin@pitower get --raw "/api/v1/namespaces/monitoring/services/http:kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=$(jq -rn --arg q "$1" '$q|@uri')"; }
```

Every silence this skill creates uses `--author=agent` and a comment starting with `[silence:<target>]`, so a set can be found and expired together:

```sh
am silence query -o json | jq -r '.[] | select(.comment | startswith("[silence:worker-01]")) | .id'
```

## Why a node-scoped matcher is not enough

Taking a node down fires alerts that have no `node` or `instance` label for that node, and they reach Discord through a `node="..."` silence. Seen when worker-01 was shut down:

- etcd (control planes): `etcdMembersDown`, `etcdInsufficientMembers`, `etcdNoLeader`, `TargetDown{job="kube-etcd"}`
- Rook Ceph (mon/OSD on the node): `CephMonDown`, `CephMonDownQuorumAtRisk`, `CephOSDDown`, `CephOSDDownHigh`, `CephOSDHostDown`, `CephPGsUnclean`, `CephHealthWarning`
- Workloads stuck while it is away or restarting after it returns: `KubePodNotReady`, `KubeContainerWaiting`, `KubeDeploymentReplicasMismatch`, `KubeStatefulSetReplicasMismatch`, `KubeDaemonSetRolloutStuck`, `KubeDaemonSetMisScheduled`, `KubeDaemonSetNotScheduled`, `KubePdbNotEnoughHealthyPods`, `KubeCPUOvercommit`, `KubeMemoryOvercommit`

Several of these keep firing (or only start, after their `for:`) once the node is `Ready` again, while its pods and Ceph daemons recover. Expiring as soon as the node is back is what lets them through.

## add

Pick the narrowest scope that covers the work. Default duration 2h; extend rather than start long.

### node `<worker-NN>`

1. Resolve the node IP: `kubectl --context=admin@pitower get node <node> -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}'`.
2. Add three silences with the same comment prefix:

```sh
T=worker-01 IP=10.20.10.1 D=2h C="[silence:$T] <what and why>"
am silence add "node=\"$T\"" --duration=$D --author=agent --comment="$C"
am silence add "instance=~\"$IP(:.*)?\"" --duration=$D --author=agent --comment="$C"
am silence add 'alertname=~"etcd(MembersDown|InsufficientMembers|NoLeader)|TargetDown|Ceph.*|KubePodNotReady|KubeContainerWaiting|Kube(Deployment|StatefulSet)ReplicasMismatch|KubeDaemonSet(RolloutStuck|MisScheduled|NotScheduled)|KubePdbNotEnoughHealthyPods|Kube(CPU|Memory)Overcommit"' --duration=$D --author=agent --comment="$C"
```

The third silence is cluster-wide for those alert names, so it also hides unrelated failures of the same kind during the window. Say so in the reply, and keep the window short.

### namespace `<ns>`

```sh
am silence add "namespace=\"<ns>\"" --duration=2h --author=agent --comment="[silence:<ns>] <what and why>"
```

### cluster

Only for cluster-wide upgrades (Talos, Kubernetes, Cilium, CNI or gateway changes):

```sh
am silence add 'alertname=~".+"' --duration=2h --author=agent --comment="[silence:cluster] <what and why>"
```

Report the silence IDs to the user.

## list

```sh
am silence query -o json | jq -r '.[] | select(.createdBy=="agent") | [.id, .endsAt, .comment, ([.matchers[] | "\(.name)\(if .isRegex then "=~" else "=" end)\(.value)"] | join(","))] | @tsv'
```

## extend

amtool cannot change a silence's end in place; `silence update` replaces it with a new ID. For each ID in the set:

```sh
am silence update <id> --duration=1h
```

## expire

Do not expire as soon as the work looks done. First confirm recovery:

1. The node (if any) is `Ready` and uncordoned; for a control plane, `talosctl -n <ip> -e <other-cp-ip> etcd status` shows all members on the same raft index.
2. Nothing is still being held back by the silences: `am alert query --silenced` is empty (or shows only alerts unrelated to the work, which the user should hear about).
3. Nothing is pending that would fire straight after:
   ```sh
   prom 'ALERTS{alertstate="pending"}' | jq -c '.data.result[].metric | {alertname, namespace, pod, node}'
   ```
   Ignore pending alerts clearly unrelated to the work; otherwise wait for them to clear (use Monitor with an until-loop, not sleeps) or extend the silence.

Then expire the whole set and confirm in the reply:

```sh
am silence query -o json | jq -r '.[] | select(.comment | startswith("[silence:<target>]")) | .id' | xargs -r -I{} kubectl --context=admin@pitower -n monitoring exec alertmanager-kube-prometheus-stack-0 -c alertmanager -- amtool --alertmanager.url=http://localhost:9093 silence expire {}
```

If recovery is not done by the end of the session, leave the silences in place with their end time and tell the user exactly when they lapse and which alerts are still held.
