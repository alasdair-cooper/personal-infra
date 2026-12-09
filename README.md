# Personal infrastructure

Production configuration for `alasdaircooper.net`. Application repositories
build and publish images; this repository defines how those images run on the VPS.

- The reverse proxy uses the root `nginx.conf` and `docker-compose.yml`. Keep its
  existing VPS directory, `~/alasdair-cooper/vps-reverse-proxy`, so deployments
  update the same Podman Compose project on port 80.
- App Compose files live in `apps/`. The [metronome](apps/metronome.yml)
  runs on port `10003`. Run **Deploy metronome** on `main`
  with the published GHCR image digest. A successful deployment records the
  pinned image in the server's Compose `.env`. Run the same workflow with a
  previous digest to roll back.

The workflows use `VPS_SSH_DESTINATION` and `VPS_SSH_KNOWN_HOSTS` repository
variables and the `VPS_SSH_KEY` secret. The metronome uses `restart: always`
so the VPS's enabled Podman 4.9 restart service starts it at boot.

## Portfolio and feed

Use **Deploy portfolio or feed** with a published GHCR digest. The workflow
keeps the original project names and ports. The feed reads `GITHUB_API_TOKEN`
from `runtime.personal-infra.env` in its VPS directory. The first deployment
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

The repository webhook signing secrets are `PUBLICATION_WEBHOOK_SECRET`
(metronome), `PORTFOLIO_PUBLICATION_WEBHOOK_SECRET`, and
`FEED_PUBLICATION_WEBHOOK_SECRET`. Run **Deploy publication webhook** to apply
changes to the receiver or its credentials.
