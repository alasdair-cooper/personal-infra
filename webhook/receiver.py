import hashlib
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import URLError
from urllib.request import Request, urlopen


DISPATCH_URL = (
    "https://api.github.com/repos/alasdair-cooper/personal-infra/"
    "actions/workflows/metronome.yml/dispatches"
)
SECRET = os.environ["GITHUB_WEBHOOK_SECRET"].encode()
TOKEN = os.environ["GH_DISPATCH_TOKEN"]
MAX_BODY = 256 * 1024


def published_metronome(event):
    run = event.get("workflow_run", {})
    return (
        event.get("action") == "completed"
        and event.get("repository", {}).get("full_name") == "alasdair-cooper/metronome"
        and run.get("path") == ".github/workflows/image.yml"
        and run.get("head_branch") == "main"
        and (run.get("head_repository") or {}).get("full_name") == "alasdair-cooper/metronome"
        and run.get("event") in ("push", "workflow_dispatch")
        and run.get("conclusion") == "success"
    )


class WebhookHandler(BaseHTTPRequestHandler):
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
        expected = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
        provided = self.headers.get("X-Hub-Signature-256", "").encode("latin-1")
        if not hmac.compare_digest(expected.encode(), provided):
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
        if not isinstance(event, dict) or not published_metronome(event):
            self.reply(204)
            return
        request = Request(
            DISPATCH_URL,
            data=json.dumps({"ref": "main", "inputs": {"digest": "latest"}}).encode(),
            headers={
                "Authorization": f"Bearer {TOKEN}",
                "Accept": "application/vnd.github+json",
                "Content-Type": "application/json",
            },
        )
        try:
            with urlopen(request, timeout=5):
                pass
        except (URLError, TimeoutError) as error:
            self.log_error("GitHub dispatch failed: %s", error)
            self.reply(502)
            return
        self.reply(204)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8080), WebhookHandler).serve_forever()
