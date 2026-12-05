#!/bin/sh
# Serializes the keys from generate.sh the way Substrate's pool loaders read
# them (encoding/json of its Go structs, so []byte fields are base64) and
# creates each Secret only if it is missing: replacing a signing pool would
# invalidate every certificate and token issued from it.
set -eu
cd /work
b64() { base64 -w0 "$1"; }
b64url() { base64 -w0 | tr '+/' '-_' | tr -d '='; }
exists() { kubectl get secret -n "$1" "$2" >/dev/null 2>&1; }

ca_pool() {
  namespace=$1 name=$2
  if exists "$namespace" "$name"; then
    echo "$namespace/$name exists"
    return
  fi
  jq -cn --arg key "$(b64 "$name.key.der")" --arg crt "$(b64 "$name.crt.der")" \
    '{CAs: [{ID: "1", SigningKeyPKCS8: $key, RootCertificateDER: $crt}], ActiveForSigning: "1"}' > "$name.pool"
  kubectl create secret generic -n "$namespace" "$name" --type=kubernetes.io/tls \
    --from-file=pool="$name.pool" --from-file=tls.crt="$name.crt" --from-file=tls.key="$name.key"
}

for pool in service-dns-ca-pool pod-identity-ca-pool postgres-ca-pool; do
  ca_pool podcertificate-controller-system "$pool"
done
ca_pool ate-system actor-id-ca-pool
ca_pool ate-system egress-mitm-ca-pool

if ! exists ate-system actor-id-ca-certs; then
  kubectl get secret -n ate-system actor-id-ca-pool -o jsonpath='{.data.tls\.crt}' | base64 -d > actor-id-ca-certs.crt
  kubectl create secret generic -n ate-system actor-id-ca-certs --from-file=ca.crt=actor-id-ca-certs.crt
fi

if ! exists ate-system actor-id-jwt-pool; then
  jq -cn --arg key "$(b64 actor-id-jwt-pool.key.der)" \
    '{Authorities: [{ID: "1", Algorithm: "ES256", SigningKeyPKCS8: $key}], ActiveForSigning: "1"}' > actor-id-jwt-pool.pool
  jq -cn --arg x "$(head -c 32 actor-id-jwt-pool.point | b64url)" --arg y "$(tail -c 32 actor-id-jwt-pool.point | b64url)" \
    '{keys: [{kty: "EC", crv: "P-256", x: $x, y: $y, kid: "1", alg: "ES256", use: "sig"}]}' > actor-id-jwt-pool.jwks
  kubectl create secret generic -n ate-system actor-id-jwt-pool \
    --from-file=pool=actor-id-jwt-pool.pool --from-file=jwks=actor-id-jwt-pool.jwks
fi
