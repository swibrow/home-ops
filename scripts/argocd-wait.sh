#!/usr/bin/env bash
# Wait for ArgoCD apps on pitower to reach the pushed commit, then Synced + Healthy.
#
#   scripts/argocd-wait.sh [-t SECONDS] [-r REV] [APP...]
#
# APP is the Application name (pitower-<category>-<app>) or the app dir
# (kubernetes/apps/pitower/<category>/<app>). With no APP, the apps are derived
# from the files changed between REV~1 and REV. REV defaults to origin/main.
# Exits 0 when every app is done, 1 on failure or timeout, printing why.
set -euo pipefail

ctx=(--context=admin@pitower)
timeout=300
rev=origin/main

while getopts "t:r:" opt; do
  case $opt in
    t) timeout=$OPTARG ;;
    r) rev=$OPTARG ;;
    *) exit 2 ;;
  esac
done
shift $((OPTIND - 1))

repo=$(git rev-parse --show-toplevel)
git -C "$repo" fetch -q origin main 2>/dev/null || true
sha=$(git -C "$repo" rev-parse "$rev")

to_app() {
  local p=${1#"$repo"/}
  p=${p%/}
  if [[ $p =~ ^kubernetes/apps/pitower/([^/]+)/([^/]+) ]]; then
    echo "pitower-${BASH_REMATCH[1]}-${BASH_REMATCH[2]}"
  elif [[ $p != */* ]]; then
    echo "$p"
  fi
}

apps=()
if (($#)); then
  for a in "$@"; do apps+=("$(to_app "$a")"); done
else
  while IFS= read -r f; do
    a=$(to_app "$f")
    [[ -n $a ]] && apps+=("$a")
  done < <(git -C "$repo" diff --name-only "$sha~1" "$sha")
  [[ ${#apps[@]} -gt 0 ]] || { echo "no app dirs changed in ${sha:0:8}; pass app names" >&2; exit 2; }
fi
mapfile -t apps < <(printf '%s\n' "${apps[@]}" | sort -u)

echo "waiting up to ${timeout}s for ${sha:0:8} on: ${apps[*]}"

get() { kubectl "${ctx[@]}" -n argocd get applications.argoproj.io "$1" -o json 2>/dev/null; }

report() {
  local app=$1 json
  json=$(get "$app") || { echo "  $app: Application does not exist"; return; }
  jq -r '
    "  \(.metadata.name): sync=\(.status.sync.status) rev=\(.status.sync.revision[0:8]) health=\(.status.health.status)",
    (.status.conditions // [] | .[] | "    condition \(.type): \(.message)"),
    (.status.operationState // {} | select(.phase != null and .phase != "Succeeded") | "    operation \(.phase): \(.message)"),
    (.status.resources // [] | .[]
      | select(.status != "Synced" or ((.health.status // "Healthy") != "Healthy"))
      | "    \(.kind)/\(.name): \(.status) \(.health.status // "") \(.health.message // "")")
  ' <<<"$json"
  local ns
  ns=$(jq -r .spec.destination.namespace <<<"$json")
  kubectl "${ctx[@]}" -n "$ns" get pods --no-headers 2>/dev/null \
    | awk '$3 != "Running" && $3 != "Completed" {print "    pod " $1 " " $3 " restarts=" $4}' || true
}

declare -A done refreshed
start=$SECONDS
while :; do
  pending=0
  for app in "${apps[@]}"; do
    [[ -n ${done[$app]:-} ]] && continue
    json=$(get "$app") || { pending=1; continue; }
    state=$(jq -r '
      [.status.sync.revision // "none", .status.sync.status, .status.health.status,
       (.status.operationState.phase // "none")] | @tsv' <<<"$json")
    IFS=$'\t' read -r app_rev sync health phase <<<"$state"
    at_rev=false
    if [[ $app_rev == "$sha" ]] || git -C "$repo" merge-base --is-ancestor "$sha" "$app_rev" 2>/dev/null; then
      at_rev=true
    fi
    if [[ $at_rev == true && $sync == Synced && ($health == Healthy || $health == Suspended) && $phase != Running ]]; then
      done[$app]=1
      echo "ok   $app ($((SECONDS - start))s)"
      continue
    fi
    if [[ $phase == Failed || $phase == Error || ($at_rev == true && $health == Degraded) ]]; then
      echo "FAIL $app"
      report "$app"
      exit 1
    fi
    if [[ $at_rev != true && -z ${refreshed[$app]:-} && $((SECONDS - start)) -ge 60 ]]; then
      kubectl "${ctx[@]}" -n argocd annotate applications.argoproj.io "$app" \
        argocd.argoproj.io/refresh=hard --overwrite >/dev/null
      refreshed[$app]=1
      echo "..   $app still at an older revision after 60s, requested a hard refresh"
    fi
    pending=1
  done
  ((pending)) || exit 0
  if ((SECONDS - start >= timeout)); then
    echo "TIMEOUT after ${timeout}s"
    for app in "${apps[@]}"; do [[ -z ${done[$app]:-} ]] && report "$app"; done
    exit 1
  fi
  sleep 10
done
