#!/usr/bin/env python3
"""vast.ai launcher: rent AI servers from this repo's templates on demand.

    python launcher/launcher.py            then open http://127.0.0.1:8800

Each endpoint gets a fixed local address, e.g. http://127.0.0.1:8800/llm and
http://127.0.0.1:8800/audio. Apps use that address (no API key needed): the
launcher adds the instance's token and forwards the request. A request to an
endpoint that is not running starts it (if auto start is on) and gets a 503
until the model is loaded. Idle endpoints are destroyed after their idle time.

Listens on 127.0.0.1 only. Standard library only, Python 3.10+.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

import endpoints  # noqa: E402
import vast  # noqa: E402

STATIC = Path(__file__).resolve().parent / "static"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
RESERVED = {"api", "static"}
HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailer",
               "transfer-encoding", "upgrade", "host", "authorization", "content-length"}
PROXY_TIMEOUT = 900  # an analysis or a long completion can take minutes


def validate_endpoints(items: list) -> list[dict]:
    seen, clean = set(), []
    for item in items:
        name = str(item.get("name", "")).strip().lower()
        if not NAME_RE.match(name) or name in RESERVED:
            raise ValueError(f"Endpoint name {name!r}: use a-z, 0-9 and -, not 'api' or 'static'")
        if name in seen:
            raise ValueError(f"Endpoint name {name!r} is used twice")
        seen.add(name)
        ref = str(item.get("template", ""))
        if ref.startswith(endpoints.VAST_PREFIX):
            if not re.fullmatch(r"[A-Za-z0-9_-]{4,80}", ref[len(endpoints.VAST_PREFIX):]):
                raise ValueError(f"{name}: {ref!r} is not a vast.ai template hash")
        else:
            endpoints.load_template(ref)
        merged = {**endpoints.ENDPOINT_DEFAULTS, **item, "name": name}
        if merged.get("kind") not in ("api", "ui"):
            raise ValueError(f"{name}: kind must be api or ui")
        for key in ("port", "idle_minutes", "ready_timeout_minutes"):
            merged[key] = int(merged[key])
        for key in ("max_price", "min_reliability", "gpu_ram_gb", "disk_gb", "max_hours"):
            merged[key] = float(merged[key] or 0)
        merged["auto_start"] = bool(merged["auto_start"])
        if not isinstance(merged.get("extra_env"), dict):
            raise ValueError(f"{name}: extra env must be an object of NAME: value")
        clean.append(merged)
    return clean


def make_handler(manager: endpoints.Manager):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            pass

        def send_json(self, code: int, payload) -> None:
            data = json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length > 0 else b""

        def json_body(self) -> dict:
            raw = self.body()
            return json.loads(raw) if raw else {}

        # -- routing ----------------------------------------------------------
        def route(self, method: str) -> None:
            path = urlsplit(self.path).path
            try:
                if path in ("/", "/index.html") and method == "GET":
                    return self.static("index.html")
                if path.startswith("/api/"):
                    if method != "GET" and not self.same_origin():
                        return self.send_json(403, {"error": "cross-site request refused"})
                    return self.api(method, path[5:])
                name = path.strip("/").split("/", 1)[0]
                if manager.endpoint(name):
                    return self.proxy(method, name)
                self.send_json(404, {"error": f"No endpoint {name!r}. Endpoints: "
                                     + ", ".join(e["name"] for e in manager.config()["endpoints"])})
            except (vast.VastError, ValueError, KeyError, TypeError) as exc:
                self.send_json(400, {"error": str(exc)})
            except Exception as exc:  # answer instead of dropping the connection
                self.send_json(500, {"error": f"{type(exc).__name__}: {exc}"})

        def same_origin(self) -> bool:
            # The UI's own POSTs; blocks other web pages from driving the launcher.
            origin = self.headers.get("Origin")
            return origin is None or urlsplit(origin).netloc == self.headers.get("Host")

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def do_DELETE(self):
            self.route("DELETE")

        def static(self, name: str) -> None:
            data = (STATIC / name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        # -- launcher API ---------------------------------------------------------
        def api(self, method: str, path: str) -> None:
            parts = path.strip("/").split("/")
            if method == "GET" and parts == ["status"]:
                return self.send_json(200, manager.status())
            if method == "GET" and parts == ["templates"]:
                return self.send_json(200, endpoints.list_templates())
            if method == "GET" and parts == ["vast-templates"]:
                return self.send_json(200, manager.account_templates())
            if method == "GET" and parts == ["presets"]:
                return self.send_json(200, manager.missing_presets())
            if method == "POST" and parts == ["settings"]:
                data = self.json_body()
                config = manager.config()
                if data.get("api_key"):
                    config["api_key"] = data["api_key"].strip()
                if "destroy_on_exit" in data:
                    config["destroy_on_exit"] = bool(data["destroy_on_exit"])
                if "endpoints" in data:
                    running = {n for n, rt in manager.runtimes.items() if rt.instance_id}
                    new = validate_endpoints(data["endpoints"])
                    gone = running - {e["name"] for e in new}
                    if gone:
                        raise ValueError("Stop these endpoints before removing them: " + ", ".join(sorted(gone)))
                    config["endpoints"] = new
                manager.store.save_config(config)
                return self.send_json(200, manager.status())
            if method == "GET" and parts == ["account"]:
                client = manager.client()
                return self.send_json(200, {"balance": client.balance(), "untracked": manager.orphans()})
            if method == "POST" and len(parts) == 3 and parts[0] == "instances" and parts[2] == "destroy":
                manager.client().destroy(int(parts[1]))
                return self.send_json(200, {"ok": True})
            if len(parts) == 3 and parts[0] == "endpoints" and manager.endpoint(parts[1]):
                name, action = parts[1], parts[2]
                if method == "POST" and action == "start":
                    manager.start(name)
                    return self.send_json(200, manager.status())
                if method == "POST" and action == "stop":
                    manager.stop(name, "Stopped by you")
                    return self.send_json(200, manager.status())
                if method == "GET" and action == "offers":
                    return self.send_json(200, manager.offers(name))
            self.send_json(404, {"error": "unknown launcher API call"})

        # -- proxy ------------------------------------------------------------------
        def proxy(self, method: str, name: str) -> None:
            body = self.body()  # read it even when refusing, to keep the connection clean
            if manager.endpoint(name).get("kind") == "ui":
                return self.send_json(400, {"error": f"{name} is a browser UI: use its Open button in the launcher"})
            target = manager.target(name)
            if not target:
                endpoint = manager.endpoint(name)
                rt = manager.runtime(name)
                retry = rt.status == "stopped" or (rt.status == "error" and time.time() - rt.error_at > 60)
                if not manager.config().get("api_key"):
                    note = "No vast.ai API key set in the launcher"
                elif retry and endpoint.get("auto_start"):
                    manager.start(name)
                    rt = manager.runtime(name)
                    note = f"Starting {name} on vast.ai; try again in a few minutes"
                elif rt.status == "error":
                    note = f"{name} failed to start: {rt.message}"
                elif rt.status == "stopped":
                    note = f"{name} is not running; start it in the launcher (auto start is off)"
                else:
                    note = f"{name} is {rt.status}: {rt.message}"
                self.send_response(503)
                data = json.dumps({"error": note, "status": rt.status}).encode()
                self.send_header("Content-Type", "application/json")
                self.send_header("Retry-After", "30")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            base, token = target
            split = urlsplit(self.path)
            rest = split.path[len(name) + 1:] or "/"
            url = base + rest + (f"?{split.query}" if split.query else "")
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
            headers["Authorization"] = f"Bearer {token}"
            request = urllib.request.Request(url, data=body if body or method in ("POST", "PUT") else None,
                                             method=method, headers=headers)
            rt = manager.runtime(name)
            manager.touch(name)
            rt.active += 1
            try:
                try:
                    response = urllib.request.urlopen(request, timeout=PROXY_TIMEOUT)
                except urllib.error.HTTPError as exc:
                    response = exc
                except (urllib.error.URLError, OSError) as exc:
                    return self.send_json(502, {"error": f"{name} did not answer: {exc}"})
                with response:
                    self.send_response(response.status if hasattr(response, "status") else response.code)
                    length = response.headers.get("Content-Length")
                    for key, value in response.headers.items():
                        if key.lower() not in HOP_HEADERS:
                            self.send_header(key, value)
                    if length is not None:
                        self.send_header("Content-Length", length)
                    else:
                        self.send_header("Connection", "close")
                        self.close_connection = True
                    self.end_headers()
                    while True:  # stream (e.g. token-by-token completions)
                        chunk = response.read1(65536) if hasattr(response, "read1") else response.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        self.wfile.flush()
            finally:
                rt.active -= 1
                manager.touch(name)

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--home", default=os.environ.get("VAST_LAUNCHER_HOME", str(Path.home() / ".vast-launcher")),
                        help="folder for config.json and state.json")
    parser.add_argument("--port", type=int, help="local port (default from config, 8800)")
    args = parser.parse_args(argv)

    manager = endpoints.Manager(endpoints.Store(Path(args.home)))
    port = args.port or manager.config().get("listen_port", 8800)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(manager))
    server.daemon_threads = True
    stopping = threading.Event()

    def monitor():
        while not stopping.wait(10):
            try:
                manager.tick()
            except Exception as exc:  # keep watching whatever happens
                print(f"monitor: {exc}", file=sys.stderr)

    def shutdown(*_):
        if stopping.is_set():
            return
        stopping.set()
        if manager.config().get("destroy_on_exit", True):
            print("Destroying running endpoints ...")
            manager.stop_all("Destroyed when the launcher closed")
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)
    threading.Thread(target=monitor, daemon=True).start()
    print(f"vast.ai launcher on http://127.0.0.1:{port}  (settings in {args.home})")
    for e in manager.config()["endpoints"]:
        print(f"  {e['name']:<10} http://127.0.0.1:{port}/{e['name']}")
    server.serve_forever()
    time.sleep(0.2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
