#!/usr/bin/env bash
# Build the Android client without exposing signing material to Gradle.
set -euo pipefail
cd "$(dirname "$0")"
keys="${GOYIMSTORE_CLIENT_KEYS:-$HOME/.local/share/goyimstore}"
tools="${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/${BUILD_TOOLS_VERSION:-37.0.0}"
if [[ ! -s "$keys/client.p12" || ! -s "$keys/client.pass" ]]; then
    echo "Missing Android signing keys in $keys. See the release instructions." >&2
    exit 1
fi

if [[ "${1:-}" != --sign-only ]]; then
    ./gradlew --no-daemon --no-configuration-cache --no-parallel --max-workers=2 \
        -Pkotlin.compiler.execution.strategy=in-process \
        -Dorg.gradle.jvmargs="-Xmx3600m -Xms128m -XX:MaxMetaspaceSize=768m -XX:ActiveProcessorCount=3 -XX:+UseSerialGC" \
        :app:assembleRelease
fi
mkdir -p dist
unsigned=app/build/outputs/apk/release/app-release-unsigned.apk
if revision=$(git rev-parse --verify HEAD 2>/dev/null); then
    metadata=$(unzip -p "$unsigned" META-INF/version-control-info.textproto)
    if [[ "$metadata" != *"revision: \"$revision\""* ]]; then
        echo "The unsigned APK belongs to another revision. Rebuild with ./release.sh." >&2
        exit 1
    fi
fi
"$tools/apksigner" sign --ks "$keys/client.p12" --ks-key-alias client \
    --ks-pass "file:$keys/client.pass" --v4-signing-enabled false \
    --out dist/GoyimStore.apk "$unsigned"
"$tools/apksigner" verify --print-certs dist/GoyimStore.apk
"$tools/zipalign" -c -P 16 4 dist/GoyimStore.apk
(cd dist && sha256sum GoyimStore.apk > GoyimStore.apk.sha256)
