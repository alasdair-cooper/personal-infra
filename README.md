# Personal infrastructure

Production configuration for `alasdaircooper.net`. Application repositories
build and publish images; this repository defines how those images run on the VPS.

- The reverse proxy uses the root `nginx.conf` and `docker-compose.yml`. Keep its
  existing VPS directory, `~/alasdair-cooper/vps-reverse-proxy`, so deployments
  update the same Podman Compose project on port 80.
- The metronome pilot runs on port `10003`. Run **Deploy metronome** on `main`
  with the published GHCR image digest. A successful deployment records the
  pinned image in the server's Compose `.env`. Run the same workflow with a
  previous digest to roll back.

The workflows use `VPS_SSH_DESTINATION` and `VPS_SSH_KNOWN_HOSTS` repository
variables and the `VPS_SSH_KEY` secret. The metronome uses `restart: always`
so the VPS's enabled Podman 4.9 restart service starts it at boot.
