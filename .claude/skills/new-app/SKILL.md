---
name: new-app
description: Deploy a new app to the pitower cluster the home-ops way - app-template kustomization, uid 2000, requests only, PVC + kopiur backups, Infisical secrets, shared CNPG database, HTTPRoute, alert tier, homepage link - then push and wait for ArgoCD. Also for porting an app from another home-ops repo (bjw-s, onedr0p, joryirving, ...). Use when the user says "deploy X", "implement X", "add X to the cluster", "port this app", pastes a github.com/<someone>/home-ops/.../apps/... link, or names a container image or chart to run.
argument-hint: <app name, image, chart, or upstream home-ops URL>
---

# New app

Every app is a directory `kubernetes/apps/pitower/<category>/<app>/`. The `pitower` ApplicationSet turns it into the Argo app `pitower-<category>-<app>`, deployed into namespace `<category>` (created by ArgoCD). Nothing is applied with kubectl.

## 1. Settle the inputs

Resolve these before writing files. Ask only for the ones you can't infer:

| Input | Default |
|---|---|
| category (= namespace) | reuse an existing one: `eza kubernetes/apps/pitower` |
| hostname | `<app>.wibrow.dev` |
| gateway | `envoy-internal`; `envoy-external` only when the user says public |
| persistent data | PVC via `components/pvc` + `components/kopiur` |
| database | Postgres tenant on the `shared` cluster (`ai` for AI apps) |
| login | Kanidm OIDC if the app supports it: hand off to the `kanidm-oidc` skill |

## 2. Porting from another home-ops repo

Fetch the upstream files rather than recalling them: `gh api repos/<owner>/<repo>/contents/<path>?ref=main --jq '.[].name'`, then `gh api ... /<file> --jq .content | base64 -d`. Translate:

- Flux `HelmRelease` -> a `helmCharts:` entry in `kustomization.yaml`; `spec.values` -> `values.yaml`.
- Their app-template version -> the version most apps here use (`rg -o 'version: 5\.[0-9.]+' kubernetes/apps --glob kustomization.yaml | sort | uniq -c`).
- `${SECRET_DOMAIN}` and other Flux substitutions -> literal values (`wibrow.dev`). Flux `postBuild` does not exist here.
- SOPS / 1Password / onepassword `ExternalSecret`s -> Infisical (`ClusterSecretStore` `infisical`, key `/<category>/<app>/<KEY>`).
- VolSync components -> `components/pvc` + `components/kopiur`.
- Their gateway names -> `envoy-internal` / `envoy-external` in `networking`, `sectionName: https`.
- Their dedicated CNPG cluster / `postgres-init` init container -> a tenant on `shared` (step 4).
- Upstream `limits` -> delete (keep only `requests`).

## 3. Files

`kustomization.yaml` (model: `kubernetes/apps/pitower/workshop/bambuddy/`):

```yaml
---
# yaml-language-server: $schema=https://raw.githubusercontent.com/SchemaStore/schemastore/master/src/schemas/json/kustomization.json
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: <category>
resources:
  - ./externalsecret.yaml          # only if the app has secrets
components:
  - ../../../../components/pvc     # only with persistent data
  - ../../../../components/kopiur
  - ../../../../components/cnpg-db-shared   # only with a database
configMapGenerator:
  - name: pvc-config
    options:
      disableNameSuffixHash: true
    literals:
      - APP_NAME=<app>-pvc
      - CLAIM_NAME=<app>
      - STORAGE_SIZE=1Gi
  - name: kopiur-config
    options:
      disableNameSuffixHash: true
    literals:
      - APP_NAME=<app>-kopiur
      - CLAIM_NAME=<app>
  - name: cnpg-db-config
    literals:
      - APP_NAME=<app>
      - SECRET_NAME=<app>-db-secret
      - CNPG_SECRET_KEY=shared-<app>
      - DB_SCHEME=postgresql        # postgresql+psycopg for psycopg 3 / SQLAlchemy
helmCharts:
  - name: app-template
    repo: oci://ghcr.io/bjw-s-labs/helm
    version: <current>
    releaseName: <app>
    namespace: <category>
    valuesFile: values.yaml
```

`values.yaml` must have:

```yaml
defaultPodOptions:
  securityContext:
    runAsUser: 2000
    runAsGroup: 2000
    fsGroup: 2000
    fsGroupChangePolicy: OnRootMismatch
controllers:
  <app>:
    annotations:
      reloader.stakater.com/auto: "true"   # when it consumes a Secret
    containers:
      app:
        image: { repository: ..., tag: <pinned tag, never latest> }
        env:
          TZ: Europe/Zurich
        resources:
          requests: { cpu: 10m, memory: 128Mi }   # requests only, no limits
service:
  app:
    controller: <app>
    ports:
      http:
        port: <port>
route:
  app:
    hostnames: [<app>.wibrow.dev]
    parentRefs:
      - name: envoy-internal
        namespace: networking
        sectionName: https
persistence:
  data:
    existingClaim: <app>
    globalMounts:
      - path: <data dir>
```

Rules that bite later if skipped:

- **uid 2000.** The kopiur mover runs as 2000 and can only read files that uid owns. An image that cannot run as 2000 needs `spec.mover.securityContext` patched to its uid in the kustomization (see `dev/forgejo`). An image that must run as root needs a root mover, and its namespace must be in the ApplicationSet `templatePatch` list in `kubernetes/argocd/clusters/pitower.yaml` (see `ai/voicestudio`).
- **No `limits`**, except extended resources like `nvidia.com/gpu`.
- Probes: add a readiness probe on a real health path when the app has one.
- A chart other than app-template: check for a `crds/` dir (`includeCRDs: true`) and for `lookup`-based auto-discovery (pin the value; ArgoCD renders offline). Configure via chart values, never kustomize patches on rendered output.
- A route that returns non-200 at `/` (auth wall, API) needs a gatus annotation, as in `selfhosted/atuin/values.yaml`:
  `gatus.home-operations.com/endpoint: "conditions: [\"[STATUS] == 401\"]"`.

## 4. Secrets and database

- Secrets: write them to Infisical with `just infisical set /<category>/<app> <KEY>` (value piped or prompted, never on the command line), then reference `/<category>/<app>/<KEY>` from `externalsecret.yaml`. Generated values: `openssl rand -hex 32 | just infisical set ...`. Never put a value in git.
- Database: copy `kubernetes/apps/pitower/database/tenants/atuin.yaml` to `<app>.yaml` (role, Database, credential ExternalSecret; `cluster.name: ai` for AI apps), add it to `tenants/kustomization.yaml`, and set the password with `openssl rand -hex 24 | just infisical set /database/tenants <APP>_PASSWORD`. The app reads `DB_URL` / `DB_HOST` ... from `<app>-db-secret`. The pgvector extension ships on `shared`.

## 5. Surroundings

- **Alert tier**: the namespace default in `kubernetes/apps/pitower/monitoring/kube-prometheus-stack/alert-tiers.yaml` applies (unlisted namespaces get tier 3). New category, or a tier that differs from the namespace's: add the namespace or an app override there. Prometheus and vmalert both load this one file.
- **Homepage**: user-facing apps get an entry under the matching group in `services.yaml` of `kubernetes/apps/pitower/selfhosted/homepage/configmap.yaml`:
  ```yaml
          - <Name>:
              icon: <app>.svg
              href: https://<app>.wibrow.dev
              description: <a few words>
  ```
  Skip infra with no UI.

## 6. Validate, ship, verify

```sh
kustomize build --enable-helm kubernetes/apps/pitower/<category>/<app> > /tmp/<app>.yaml
rg -n 'limits:' /tmp/<app>.yaml          # should only match nvidia.com/gpu
```

HTTPRoutes render as `v1alpha2` offline (no cluster capabilities); that's expected, ArgoCD renders `v1`.

Commit straight to `main`, staging explicit paths only (other sessions share this tree), Conventional Commit `feat(<category>): add <app>`, signed off. Push. Then:

```sh
kubectl --context=admin@pitower -n argocd get applications.argoproj.io pitower-<category>-<app>   # repeat until Synced + Healthy
curl -sI https://<app>.wibrow.dev | head -1
```

If it stays OutOfSync or Degraded, continue with the `cluster-triage` skill scoped to the namespace. Report the URL and anything left for the user (Infisical values to fill, first-login steps).
