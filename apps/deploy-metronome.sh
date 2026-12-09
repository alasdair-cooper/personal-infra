#!/bin/sh
set -eu

export METRONOME_IMAGE="$1"
health_url=http://127.0.0.1/metronome/
compose_hash=$(sha256sum docker-compose.yml | cut -d ' ' -f 1)
if [ -f .env ] && grep -Fqx "METRONOME_IMAGE=$METRONOME_IMAGE" .env &&
    [ -f .personal-infra-compose ] && [ "$(cat .personal-infra-compose)" = "$compose_hash" ] &&
    curl -fsS --max-time 8 "$health_url" -o /dev/null; then
    echo "Requested image is already deployed"
    exit 0
fi
podman pull "$METRONOME_IMAGE"
if podman compose up --force-recreate -d &&
    curl -fsS --max-time 8 --retry 5 --retry-connrefused --retry-all-errors "$health_url" -o /dev/null; then
    printf 'METRONOME_IMAGE=%s\n' "$METRONOME_IMAGE" > .env.next
    mv .env.next .env
    printf '%s\n' "$compose_hash" > .personal-infra-compose.next
    mv .personal-infra-compose.next .personal-infra-compose
else
    echo "Metronome did not become healthy" >&2
    if [ -f .env ]; then
        unset METRONOME_IMAGE
        podman compose up --force-recreate -d
    else
        podman compose down
    fi
    exit 1
fi
