"""Loopback-only ActionHub server. Project files stay on this machine."""
import argparse
import datetime as dt
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import secrets
import tempfile
import threading
from urllib.parse import urlsplit

from plan_forecast import date_or_none, forecast
from plans import parse_markdown_plan

ROOT = Path(__file__).resolve().parent
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
CHECKBOX = re.compile(r"^(\s*[-*]\s+)\[[ xX]\](\s+.+)$")
ASSETS = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"),
          "/app.js": ("app.js", "text/javascript")}


class Board:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.csrf = secrets.token_urlsafe(32)

    def path(self, name):
        if not isinstance(name, str) or not ID.fullmatch(name):
            raise ValueError("Invalid project ID")
        target = self.folder / f"{name}.md"
        if target.is_symlink():
            raise ValueError("Symlinked projects are not supported")
        return target

    def seed(self):
        for sample in sorted((ROOT / "examples").glob("*.md")):
            dest = self.path(sample.stem)
            if not dest.exists():
                today = dt.date.today()
                deadline = today + dt.timedelta(days=5 if sample.stem == "release-demo" else 8)
                text = sample.read_text(encoding="utf-8").replace("depends_on:", f"due: {deadline}\ndepends_on:", 1)
                if sample.stem == "release-demo":
                    text = text.replace("guide (60m)", f"guide (60m) @{today}", 1)
                self.write(dest, text)

    def state(self):
        with self.lock:
            plans = []
            for file in sorted(self.folder.glob("*.md")):
                if file.is_symlink() or not file.is_file() or not ID.fullmatch(file.stem):
                    continue
                p = parse_markdown_plan(file)
                p["id"] = file.stem
                plans.append(p)
            today = dt.date.today()
            result, total = forecast(plans, {}, [], today)
            for p in plans:
                p["forecast"] = result[p["id"]]
            return {"plans": plans, "forecast": total, "today": today.isoformat(), "csrf": self.csrf}

    def write(self, target, content):
        name = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=self.folder, delete=False) as file:
                name = Path(file.name)
                file.write(content)
            name.replace(target)
        finally:
            if name is not None:
                name.unlink(missing_ok=True)

    def create(self, body):
        dest = self.path(body.get("id"))
        md = body.get("markdown")
        if not isinstance(md, str) or not md.strip():
            raise ValueError("Enter a Markdown project")
        with self.lock:
            if dest.exists():
                raise ValueError("A project with this ID already exists")
            self.write(dest, md.rstrip() + "\n")

    def change(self, body):
        dest = self.path(body.get("id"))
        line = body.get("line")
        op = body.get("operation")
        if type(line) is not int or line < 0 or op not in {"toggle", "schedule"}:
            raise ValueError("Invalid task change")
        with self.lock:
            lines = dest.read_text(encoding="utf-8").splitlines()
            if line >= len(lines) or lines[line] != body.get("expected"):
                raise ValueError("Project changed. Refresh before editing this task.")
            match = CHECKBOX.fullmatch(lines[line])
            if not match:
                raise ValueError("The selected line is not a task")
            prefix, suffix = match.groups()
            if op == "toggle":
                done = body.get("done")
                if type(done) is not bool:
                    raise ValueError("Invalid done value")
                lines[line] = prefix + ("[x]" if done else "[ ]") + suffix
            else:
                day = body.get("date")
                if day != "" and not date_or_none(day):
                    raise ValueError("Invalid date")
                status = lines[line][len(prefix):len(prefix)+3]
                suffix = re.sub(r"\s+@\d{4}-\d{2}-\d{2}\b", "", suffix).rstrip()
                lines[line] = prefix + status + suffix + (f" @{day}" if day else "")
            self.write(dest, "\n".join(lines) + "\n")


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, data, mime="application/json"):
        if isinstance(data, dict):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        for k, v in {"Content-Type": mime + "; charset=utf-8", "Content-Length": str(len(data)),
                     "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                     "Content-Security-Policy": "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'",
                     "Referrer-Policy": "no-referrer"}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def allowed(self):
        return self.headers.get("Host") in self.server.allowed_hosts

    def do_GET(self):
        if not self.allowed():
            return self.respond(403, {"error": "Open this board via its localhost URL"})
        path = urlsplit(self.path).path
        if path in ASSETS:
            name, mime = ASSETS[path]
            return self.respond(200, (ROOT / "web" / name).read_bytes(), mime)
        if path == "/favicon.ico":
            return self.respond(204, b"", "image/x-icon")
        if path == "/api/state":
            return self.respond(200, self.server.board.state())
        return self.respond(404, {"error": "Not found"})

    def do_POST(self):
        if not self.allowed() or self.headers.get("Origin") not in self.server.allowed_origins or not secrets.compare_digest(
            self.headers.get("X-ActionHub-CSRF", "").encode(), self.server.board.csrf.encode()
        ):
            return self.respond(403, {"error": "Request was not from this board"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 256_000 or self.headers.get_content_type() != "application/json":
                return self.respond(400, {"error": "Expected a JSON request under 256 KB"})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/api/projects":
                self.server.board.create(body)
            elif self.path == "/api/tasks":
                self.server.board.change(body)
            else:
                return self.respond(404, {"error": "Not found"})
            return self.respond(HTTPStatus.OK, {"ok": True})
        except (ValueError, FileNotFoundError) as exc:
            message = "Project not found" if isinstance(exc, FileNotFoundError) else str(exc)
            return self.respond(400, {"error": message})


def make_server(folder, port=8890, demo=False):
    board = Board(folder)
    if demo:
        board.seed()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    port = server.server_address[1]
    server.board = board
    server.allowed_hosts = {f"{host}:{port}" for host in ("127.0.0.1", "localhost")}
    server.allowed_origins = {"http://" + host for host in server.allowed_hosts}
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=ROOT / "data" / "plans")
    parser.add_argument("--port", type=int, default=8890)
    parser.add_argument("--demo", action="store_true", help="Copy fictional projects into the data directory")
    args = parser.parse_args()
    with make_server(args.data, args.port, args.demo) as server:
        print(f"ActionHub → http://127.0.0.1:{server.server_address[1]}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
