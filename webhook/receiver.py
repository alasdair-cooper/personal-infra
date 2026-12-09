import base64
import hashlib
import hmac
import json
import os
import subprocess
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


REPOSITORY = "/repos/alasdair-cooper/personal-infra"
APPS = json.loads(Path(__file__).with_name("catalog.json").read_text())
WEBHOOK_KEYS = json.loads(base64.b64decode(
    os.environ.get("PUBLICATION_WEBHOOK_SECRETS_B64", "e30="), validate=True,
))
SIGNING_SECRETS = {}
for name, app in APPS.items():
    secret = WEBHOOK_KEYS.get(name) or os.environ.get(app.get("webhook_secret_env", ""), "")
    if secret:
        SIGNING_SECRETS[name] = secret.encode()
MAX_BODY = 256 * 1024


def github_request(path, token, data=None):
    request = Request(
        "https://api.github.com" + path,
        data=None if data is None else json.dumps(data).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
        },
    )
    with urlopen(request, timeout=3) as response:
        return response.read()


def jwt_segment(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


class GitHubApp:
    def __init__(self):
        self.app_id = os.environ["PUBLICATION_APP_ID"]
        self.installation_id = os.environ.get("PUBLICATION_APP_INSTALLATION_ID")
        self.private_key = base64.b64decode(os.environ["PUBLICATION_APP_PRIVATE_KEY_B64"], validate=True)
        self.lock = threading.Lock()
        self.token = ""
        self.expires_at = 0

    def jwt(self):
        now = int(time.time())
        claims = {"iss": self.app_id, "iat": now - 60, "exp": now + 480}
        payload = b".".join((
            jwt_segment(b'{"alg":"RS256","typ":"JWT"}'),
            jwt_segment(json.dumps(claims).encode()),
        ))
        with tempfile.NamedTemporaryFile() as key_file:
            key_file.write(self.private_key)
            key_file.flush()
            signature = subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", key_file.name],
                input=payload, capture_output=True, check=True, timeout=2,
            ).stdout
        return (payload + b"." + jwt_segment(signature)).decode()

    def installation_token(self):
        with self.lock:
            if time.time() < self.expires_at - 60:
                return self.token
            jwt = self.jwt()
            if not self.installation_id:
                installation = json.loads(github_request(REPOSITORY + "/installation", jwt))
                self.installation_id = installation["id"]
            installation_id = int(self.installation_id)
            credentials = json.loads(github_request(
                f"/app/installations/{installation_id}/access_tokens",
                jwt,
                {"repositories": ["personal-infra"], "permissions": {"actions": "write"}},
            ))
            self.token = credentials["token"]
            expires_at = credentials["expires_at"].replace("Z", "+00:00")
            self.expires_at = datetime.fromisoformat(expires_at).timestamp()
            return self.token


def published_image(event, app):
    repository = APPS[app].get("repository", f"alasdair-cooper/{app}")
    run = event.get("workflow_run", {})
    return (
        event.get("action") == "completed"
        and event.get("repository", {}).get("full_name") == repository
        and run.get("path") == ".github/workflows/image.yml"
        and run.get("head_branch") == "main"
        and (run.get("head_repository") or {}).get("full_name") == repository
        and run.get("event") in ("push", "workflow_dispatch")
        and run.get("conclusion") == "success"
    )


class WebhookHandler(BaseHTTPRequestHandler):
    app = GitHubApp()

    def reply(self, code):
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        if self.path != "/_deploy/github":
            self.reply(404)
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.reply(411)
            return
        if not 0 < length <= MAX_BODY:
            self.reply(413)
            return
        self.connection.settimeout(5)
        try:
            body = self.rfile.read(length)
        except TimeoutError:
            self.reply(408)
            return
        provided = self.headers.get("X-Hub-Signature-256", "").encode("latin-1")
        signed_app = None
        for app, secret in SIGNING_SECRETS.items():
            expected = b"sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest().encode()
            if hmac.compare_digest(expected, provided):
                signed_app = app
                break
        if signed_app is None:
            self.reply(403)
            return
        if self.headers.get("X-GitHub-Event") != "workflow_run":
            self.reply(204)
            return
        try:
            event = json.loads(body)
        except ValueError:
            self.reply(400)
            return
        if not isinstance(event, dict) or not published_image(event, signed_app):
            self.reply(204)
            return
        try:
            github_request(
                f"{REPOSITORY}/actions/workflows/migrate-app.yml/dispatches",
                self.app.installation_token(),
                {"ref": "main", "inputs": {"app": signed_app, "digest": "latest"}},
            )
        except (URLError, TimeoutError, subprocess.SubprocessError, ValueError, KeyError) as error:
            self.log_error("GitHub dispatch failed: %s", error)
            self.reply(502)
            return
        self.reply(204)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), WebhookHandler).serve_forever()
