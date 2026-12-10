# Personal infrastructure

Production configuration for `alasdaircooper.net`. Application repositories
build and publish images; this repository defines how those images run on the VPS.

The [app catalog](apps/catalog.json) defines the apps, private addresses, and
public routes. It supplies the webhook allowlist and generates standard app
Compose files, deployment settings, and the routes in `nginx.conf.template`.
The workflow writes the rendered `nginx.conf` to the existing
`~/alasdair-cooper/vps-reverse-proxy` project on the VPS.

The workflows use `VPS_SSH_DESTINATION` and `VPS_SSH_KNOWN_HOSTS` repository
variables and the `VPS_SSH_KEY` secret. The metronome uses `restart: always`
so the VPS's enabled Podman 4.9 restart service starts it at boot.

## Add an app

1. Publish the image from `.github/workflows/image.yml` on the app repo's
   `main` branch.
2. Add an entry to `apps/catalog.json` with the public `path` (including its
   trailing slash) and an unused private `address`. By default the app named
   `timer` uses `alasdair-cooper/timer`, `ghcr.io/alasdair-cooper/timer`, and
   container port `80`. Set `repository`, `image`, `port`, or `health_path`
   to override those defaults. Use `compose` for an app with a custom Compose
   file, as the feed does.
3. Once the proxy workflow has applied the route, run **Deploy app** on `main`.
   Enter the catalog key and a published digest or `latest`. Use the same
   workflow with a previous digest to roll back.
4. For automatic deploys, register a signed `workflow_run` repository webhook
   at `https://alasdaircooper.net/_deploy/github`. Store its signing secret
   under the catalog key in the `PUBLICATION_WEBHOOK_SECRETS` Actions secret,
   a JSON object. Run **Deploy publication webhook** before activating the hook.

Preview the generated proxy config locally with
`python3 apps/render.py nginx nginx.conf.template > nginx.conf`.

## Application network

Only Nginx publishes a web port on the VPS. The reverse-proxy workflow creates
the `personal-infra-apps` Podman bridge (`10.89.81.0/24`) if it does not exist.
Nginx reaches the metronome at `10.89.81.101:80`, the portfolio at
`10.89.81.102:80`, and the feed API at `10.89.81.103:8080`. These are fixed
private addresses because the VPS's Podman DNS did not resolve the services
reliably. The feed deployment attaches its API to the bridge after Compose
starts it, keeping the Aspire dashboard on its own network.

## Feed runtime configuration

The feed reads `GITHUB_API_TOKEN` from `runtime.personal-infra.env` in its VPS
directory. The first deployment
copies the token from the existing API container without printing it.

## Automatic image deployment

The metronome, portfolio, and feed repositories send GitHub `workflow_run`
deliveries to `/_deploy/github`. The receiver checks each repository's
signature and only dispatches after its image workflow succeeds on `main`.
The deploy workflow resolves `latest` to a digest and skips the update if that
image is already serving.

The receiver uses a private GitHub App installed only on `personal-infra` with
**Actions: Read and write**. Set `PUBLICATION_APP_ID` and, optionally,
`PUBLICATION_APP_INSTALLATION_ID` as Actions variables. Set
`PUBLICATION_APP_PRIVATE_KEY` as an Actions secret. The receiver uses that key
to mint short-lived installation tokens automatically.

The three existing repository hooks keep their existing signing secrets.
Run **Deploy publication webhook** after changing credentials; catalog
changes update the receiver automatically.

The receiver is a single-file ASP.NET Core API (`webhook/receiver.cs`).
`webhook/Dockerfile` publishes it with .NET 10 Native AOT; the runtime image
contains the native executable and does not require Python or a .NET runtime.
To validate the Linux image locally, start Podman and run from the repository
root:

```sh
podman build -f webhook/Dockerfile webhook
```
