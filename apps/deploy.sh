#!/bin/sh
set -eu
umask 077

digest=$2
registry_user=$3
. ./settings.personal-infra.sh
test "$project" = "$1"

want="$image@$digest"
compose_hash=$(sha256sum "$compose_file" | cut -d ' ' -f 1)

uses_image() (
    expected=$(podman image inspect --format '{{.Id}}' "$1") || exit 1
    actual=$(podman container inspect --format '{{.Image}}' "$container") || exit 1
    [ -n "$expected" ] && [ "${expected#sha256:}" = "${actual#sha256:}" ]
)

if [ -f "$image_state" ] && grep -Fqx "$image_prefix$want" "$image_state" &&
    [ -f .personal-infra-compose ] && [ "$(cat .personal-infra-compose)" = "$compose_hash" ] &&
    uses_image "$want" &&
    curl -fsS --max-time 8 "$health_url" -o /dev/null; then
    echo "Requested image is already deployed"
    exit 0
fi

if ! podman pull "$want"; then
    auth_dir=$(mktemp -d)
    trap 'rm -f "$auth_dir/auth.json"; rmdir "$auth_dir"' EXIT
    podman login --authfile "$auth_dir/auth.json" --username "$registry_user" --password-stdin ghcr.io
    podman pull --authfile "$auth_dir/auth.json" "$want"
fi

if [ -n "$runtime_key" ] && [ ! -f "$runtime_env" ]; then
    setting=$(podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$container" |
        awk -v prefix="$runtime_key=" 'index($0, prefix) == 1 && length($0) > length(prefix) { print; exit }')
    test -n "$setting"
    printf '%s\n' "$setting" > "$runtime_env.next"
    mv "$runtime_env.next" "$runtime_env"
    unset setting
fi

rollback=
if previous_image=$(podman container inspect --format '{{.Image}}' "$container" 2>/dev/null); then
    rollback="localhost/personal-infra/$project:rollback"
    podman tag "$previous_image" "$rollback"
fi

compose() (
    export "$image_variable=$1"
    shift
    # Podman Compose 1.0.6 lets .env override the exported image.
    podman compose --env-file /dev/null -p "$project" -f "$compose_file" "$@"
)

deploy() {
    compose "$1" up --force-recreate -d || return
    if [ -n "$network_address" ]; then
        # Podman Compose 1.0.6 cannot assign an IP to just one of two networks.
        podman network connect --ip "$network_address" personal-infra-apps "$container" || return
    fi
    if ! uses_image "$1"; then
        echo "Container $container does not use requested image $1" >&2
        return 1
    fi
    curl -fsS --max-time 8 --retry 5 --retry-connrefused --retry-all-errors "$health_url" -o /dev/null
}

if deploy "$want"; then
    printf '%s%s\n' "$image_prefix" "$want" > "$image_state.next"
    mv "$image_state.next" "$image_state"
    printf '%s\n' "$compose_hash" > .personal-infra-compose.next
    mv .personal-infra-compose.next .personal-infra-compose
else
    if [ -n "$rollback" ]; then
        echo "Deployment failed; restoring the previous local image" >&2
        deploy "$rollback"
    else
        echo "Initial deployment failed; removing the new containers" >&2
        compose "$want" down
    fi
    exit 1
fi
