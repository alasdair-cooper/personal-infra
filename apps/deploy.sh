#!/bin/sh
set -eu
umask 077

project=$1
digest=$2
registry_user=$3
case "$project" in
    portfolio-blog)
        image=ghcr.io/alasdair-cooper/portfolio-blog
        container=portfolio-blog_portfolio-blog_1
        health_url=http://127.0.0.1/
        ;;
    csharplang-ldm-feed)
        image=ghcr.io/alasdair-cooper/csharplang-ldm-feed-api
        container=csharplang-ldm-feed_api_1
        health_url=http://127.0.0.1/csharplang-ldm-feed/feed
        ;;
    *) exit 1 ;;
esac

want="$image@$digest"
compose_hash=$(sha256sum compose.personal-infra.yml | cut -d ' ' -f 1)
if [ -f .personal-infra-image ] && [ "$(cat .personal-infra-image)" = "$want" ] &&
    [ -f .personal-infra-compose ] && [ "$(cat .personal-infra-compose)" = "$compose_hash" ] &&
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

if [ "$project" = csharplang-ldm-feed ] && [ ! -f runtime.personal-infra.env ]; then
    token=$(podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$container" |
        sed -n 's/^GITHUB_API_TOKEN=//p')
    test -n "$token"
    printf 'GITHUB_API_TOKEN=%s\n' "$token" > runtime.personal-infra.env.next
    mv runtime.personal-infra.env.next runtime.personal-infra.env
    unset token
fi

previous_image=$(podman inspect --format '{{.Image}}' "$container")
rollback="localhost/personal-infra/$project:rollback"
podman tag "$previous_image" "$rollback"

deploy() {
    DEPLOY_IMAGE="$1" podman compose -p "$project" -f compose.personal-infra.yml up --force-recreate -d || return
    if [ "$project" = csharplang-ldm-feed ]; then
        # Podman Compose 1.0.6 cannot assign an IP to just one of two networks.
        podman network connect --ip 10.89.81.103 personal-infra-apps "$container" || return
    fi
    curl -fsS --max-time 8 --retry 5 --retry-connrefused --retry-all-errors "$health_url" -o /dev/null
}

if deploy "$want"; then
    printf '%s\n' "$want" > .personal-infra-image.next
    mv .personal-infra-image.next .personal-infra-image
    printf '%s\n' "$compose_hash" > .personal-infra-compose.next
    mv .personal-infra-compose.next .personal-infra-compose
else
    echo "Deployment failed; restoring the previous local image" >&2
    deploy "$rollback"
    exit 1
fi
