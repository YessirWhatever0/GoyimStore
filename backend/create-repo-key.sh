#!/usr/bin/env bash
# Run once as the service user, on a fresh instance. Never replace a live key.
set -euo pipefail
umask 077
dir="${KEY_DIR:-keys}"
mkdir -p "$dir"
for file in repo.pass repo.p12 repo.crt; do
    if [[ -e "$dir/$file" ]]; then
        echo "Signing material exists in $dir. Refusing to replace it." >&2
        exit 1
    fi
done
work=$(mktemp -d "$dir/.signing.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
openssl rand -hex 32 > "$work/repo.pass"
openssl req -new -x509 -sha256 -newkey rsa:4096 -nodes -days 10950 \
    -subj '/CN=GoyimStore Repository' -keyout "$work/private.pem" -out "$work/repo.crt"
openssl pkcs12 -export -in "$work/repo.crt" -inkey "$work/private.pem" \
    -name repo -passout "file:$work/repo.pass" -out "$work/repo.p12"
for file in repo.pass repo.p12 repo.crt; do
    ln "$work/$file" "$dir/$file"
done
openssl x509 -in "$dir/repo.crt" -outform DER | openssl dgst -sha256 -r | cut -d' ' -f1 | tr 'a-f' 'A-F'
