#!/usr/bin/env python3
"""Content Studio dashboard server (local only: http://127.0.0.1:4777)."""
import json, mimetypes, os, re, subprocess, sys, webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("STUDIO_PORT", 4777))
SERVE_DIRS = {"dashboard", "data", "footage", "edits", "carousels", "brain"}
DATA_FILES = {"calendar", "scripts", "styles", "footage", "edits", "carousels", "reels", "trends"}


def state():
    out = {}
    for n in DATA_FILES:
        p = ROOT / "data" / f"{n}.json"
        out[n] = json.loads(p.read_text()) if p.exists() else []
    pf = ROOT / "data" / "profile.json"
    out["profile"] = json.loads(pf.read_text()) if pf.exists() else {"name": "there", "handle": "@yourhandle"}
    out["brain"] = {p.name: p.read_text() for p in sorted((ROOT / "brain").glob("*.md"))}
    inbox = ROOT / "footage" / "inbox"
    out["inbox_count"] = len([p for p in inbox.iterdir() if not p.name.startswith(".")]) if inbox.exists() else 0
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json", extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = unquote(urlparse(self.path).path)
        if path in ("/", "/index.html"):
            path = "/dashboard/index.html"
        if path == "/api/state":
            return self._send(200, state())
        rel = Path(path.lstrip("/"))
        if not rel.parts or rel.parts[0] not in SERVE_DIRS or ".." in rel.parts:
            return self._send(404, "not found", "text/plain")
        f = ROOT / rel
        if not f.is_file():
            return self._send(404, "not found", "text/plain")
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        if f.suffix.lower() == ".mov":
            ctype = "video/quicktime"
        size = f.stat().st_size
        rng = self.headers.get("Range")
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            start = int(m.group(1) or 0)
            end = int(m.group(2)) if m.group(2) else size - 1
            end = min(end, size - 1)
            with open(f, "rb") as fh:
                fh.seek(start)
                data = fh.read(end - start + 1)
            return self._send(206, data, ctype, {"Content-Range": f"bytes {start}-{end}/{size}", "Accept-Ranges": "bytes"})
        self._send(200, f.read_bytes(), ctype, {"Accept-Ranges": "bytes"})

    def do_POST(self):
        if self.headers.get("Origin") not in (None, f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, {"error": "bad origin"})
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        path = urlparse(self.path).path
        if path == "/api/save":
            name, content = body.get("name", ""), body.get("content")
            if name in DATA_FILES and name != "reels":
                (ROOT / "data" / f"{name}.json").write_text(json.dumps(content, indent=1))
                return self._send(200, {"ok": True})
            if re.fullmatch(r"brain/[a-z0-9-]+\.md", name):
                (ROOT / name).write_text(content)
                return self._send(200, {"ok": True})
            return self._send(400, {"error": "not allowed"})
        if path == "/api/reveal":
            rel = Path(body.get("path", ""))
            f = (ROOT / rel).resolve()
            if ROOT in f.parents and f.exists():
                subprocess.run(["open", "-R", str(f)])
                return self._send(200, {"ok": True})
            return self._send(400, {"error": "bad path"})
        self._send(404, {"error": "unknown"})


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), H)
    url = f"http://127.0.0.1:{PORT}/"
    print(f"Content Studio running at {url}  (close this window to stop)")
    if "--no-open" not in sys.argv:
        webbrowser.open(url)
    srv.serve_forever()
