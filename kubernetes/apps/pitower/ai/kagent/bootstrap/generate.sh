#!/bin/sh
# Writes the key material `kagent install` creates in PrepareSubstrate: four
# Ed25519 CAs, the ECDSA P-256 egress MITM CA and the ES256 actor JWT key, all
# as PKCS#8 DER plus a self-signed CA certificate.
set -eu
cd /work

ca() {
  name=$1 algorithm=$2
  if [ "$algorithm" = ed25519 ]; then
    openssl genpkey -algorithm ed25519 -out "$name.key"
  else
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$name.key"
  fi
  openssl req -x509 -new -key "$name.key" -out "$name.crt" -days 3650 \
    -subj "/CN=$(openssl rand -hex 16)" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,digitalSignature,keyCertSign"
  openssl pkcs8 -topk8 -nocrypt -in "$name.key" -outform DER -out "$name.key.der"
  openssl x509 -in "$name.crt" -outform DER -out "$name.crt.der"
}

for pool in service-dns-ca-pool pod-identity-ca-pool postgres-ca-pool actor-id-ca-pool; do
  ca "$pool" ed25519
done
ca egress-mitm-ca-pool p256

openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out actor-id-jwt-pool.key
openssl pkcs8 -topk8 -nocrypt -in actor-id-jwt-pool.key -outform DER -out actor-id-jwt-pool.key.der
openssl pkey -in actor-id-jwt-pool.key -pubout -outform DER | tail -c 64 > actor-id-jwt-pool.point
