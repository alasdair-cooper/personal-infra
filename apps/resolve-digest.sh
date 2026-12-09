#!/bin/sh
set -eu

repository=$1
digest=$2
if [ "$digest" = latest ]; then
    response=$(curl -fsS "https://ghcr.io/token?service=ghcr.io&scope=repository:$repository:pull")
    token=$(printf '%s\n' "$response" | jq -er .token)
    headers=$(curl -fsSI -H "Authorization: Bearer $token" \
        -H 'Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json' \
        "https://ghcr.io/v2/$repository/manifests/latest")
    digest=$(printf '%s\n' "$headers" |
        awk 'tolower($1) == "docker-content-digest:" {sub(/\r$/, "", $2); print $2}')
fi

if [ "${#digest}" -ne 71 ] ||
    ! printf '%s\n' "$digest" | grep -Exq 'sha256:[0-9a-f]{64}'; then
    echo "Expected a sha256 image digest" >&2
    exit 1
fi
printf '%s\n' "$digest"
