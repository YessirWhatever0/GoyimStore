#!/usr/bin/env bash
# Receive an already signed APK on stdin. The Android private key stays off the server.
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! "${1:-}" =~ ^[1-9][0-9]*$ || ! "${2:-}" =~ ^[0-9a-f]{64}$ ]]; then
    echo "Usage: $0 VERSION_CODE EXPECTED_SHA256 < GoyimStore.apk" >&2
    exit 2
fi
docker run --rm -i --network none --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --tmpfs /tmp:rw,noexec,nosuid,size=128m \
    -v "$PWD/client:/client" goyimstore-worker sh -ec '
        cat > /tmp/client.apk
        printf "%s  /tmp/client.apk\n" "$2" | sha256sum --check
        python3 -m goyimstore.client /tmp/client.apk "$1"
    ' -- "$1" "$2"
