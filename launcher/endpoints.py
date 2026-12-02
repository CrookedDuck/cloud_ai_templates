"""Endpoints: named vast.ai servers the launcher rents, watches and shuts down.

An endpoint is a template from this repo (template-*.json) plus rental limits
(max $/hour, reliability) and idle rules. Starting one finds the cheapest
matching offer, rents it with a fresh API token, waits until the server's
health check answers, then the local proxy forwards requests to it.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import vast

REPO = Path(__file__).resolve().parent.parent
LABEL_PREFIX = "vast-launcher:"

CONSOLE_URL = "https://cloud.vast.ai/instances/"
PORTAL_PORT = 1111  # vast.ai's Instance Portal in every template here

ENDPOINT_DEFAULTS = {
    "title": "", "template": "", "kind": "api", "port": 8000, "health": "/health", "max_price": 0.5,
    "min_reliability": 0.97, "gpu_ram_gb": 0, "disk_gb": 0, "idle_minutes": 15,
    "ready_timeout_minutes": 40, "max_hours": 6, "auto_start": True, "extra_env": {},
}

# Short names for the templates the apps already use; others get their file name.
PRESET_NAMES = {"template-music-structure.json": "audio", "template-llm-api-24gb.json": "llm"}


VAST_PREFIX = "vast:"  # endpoint template refs to the account's own vast.ai templates


def template_env(template: dict) -> dict:
    env = template.get("env") or ""
    return dict(env) if isinstance(env, dict) else vast.parse_docker_options(env)


def template_filters(template: dict) -> dict:
    """extra_filters: an object in repo files, sometimes a JSON string from the API."""
    raw = template.get("extra_filters") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {}
    return dict(raw) if isinstance(raw, dict) else {}


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:31].strip("-") or "template"


def preset_for(file: str, template: dict, name: str = "") -> dict:
    """An endpoint for a repo template, guessed from its ports and GPU size.

    API templates (music structure, LLM API) are used through the proxy.
    UI templates (ComfyUI, LLM chat) are opened in the browser; the launcher
    sees none of that traffic, so only the watchdog on the instance stops them.
    """
    ports = vast.exposed_ports(template_env(template))
    gpu_gb = float((template_filters(template).get("gpu_ram") or {}).get("gte", 0) or 0) / 1000
    price = 0.35 if gpu_gb <= 12 else 0.5 if gpu_gb <= 16 else 0.6 if gpu_gb <= 24 else 0.9
    preset = dict(ENDPOINT_DEFAULTS, template=file, title=template.get("name", file), max_price=price,
                  name=name or PRESET_NAMES.get(file, file[len("template-"):-len(".json")]))
    if 8188 in ports:  # ComfyUI: big model downloads on first start
        preset.update(kind="ui", port=8188, health="/system_stats", idle_minutes=30,
                      ready_timeout_minutes=90, auto_start=False)
    elif 7500 in ports:  # Open WebUI chat
        preset.update(kind="ui", port=7500, health="/health", idle_minutes=30, auto_start=False)
    elif 8010 in ports:
        preset.update(port=8010)
    elif 8000 in ports:
        preset.update(port=8000)
    return preset


def repo_presets() -> list[dict]:
    presets = []
    for path in sorted(REPO.glob("template-*.json")):
        try:
            presets.append(preset_for(path.name, json.loads(path.read_text())))
        except (ValueError, OSError):
            continue
    # The two API endpoints first: those are what apps point at.
    return sorted(presets, key=lambda e: (e["kind"] != "api", e["name"] not in ("audio", "llm"), e["name"]))


def default_config() -> dict:
    return {"api_key": "", "listen_port": 8800, "destroy_on_exit": True, "endpoints": repo_presets()}


class Store:
    """config.json (settings, endpoints) and state.json (running instances)."""

    def __init__(self, home: Path):
        self.home = home
        self.home.mkdir(parents=True, exist_ok=True)
        self.config_path = home / "config.json"
        self.state_path = home / "state.json"

    def _read(self, path: Path, default):
        try:
            return json.loads(path.read_text())
        except (OSError, ValueError):
            return default

    def _write(self, path: Path, data) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.chmod(tmp, 0o600)  # holds the API key and instance tokens
        tmp.replace(path)

    def config(self) -> dict:
        config = self._read(self.config_path, None)
        if config is None:
            config = default_config()
            self._write(self.config_path, config)
        config.setdefault("endpoints", [])
        config["endpoints"] = [dict(ENDPOINT_DEFAULTS, **e) for e in config["endpoints"]]
        return config

    def save_config(self, config: dict) -> None:
        self._write(self.config_path, config)

    def state(self) -> dict:
        return self._read(self.state_path, {})

    def save_state(self, state: dict) -> None:
        self._write(self.state_path, state)


def load_template(name: str, client=None) -> dict:
    """A repo template file, or with a vast: ref the account's vast.ai template."""
    if name.startswith(VAST_PREFIX):
        if client is None:
            raise vast.VastError("vast.ai templates need the API key")
        found = client.template(name[len(VAST_PREFIX):])
        if not found:
            raise vast.VastError(f"vast.ai template {name[len(VAST_PREFIX):]} not found (deleted or renamed?)")
        return found
    path = (REPO / name).resolve()
    if path.parent != REPO or not path.name.startswith("template-") or path.suffix != ".json":
        raise vast.VastError(f"Unknown template {name!r}: use a template-*.json file from this repo")
    return json.loads(path.read_text())


def list_templates() -> list[dict]:
    found = []
    for path in sorted(REPO.glob("template-*.json")):
        try:
            data = json.loads(path.read_text())
        except ValueError:
            continue
        env = vast.parse_docker_options(data.get("env", ""))
        found.append({"file": path.name, "name": data.get("name", path.stem),
                      "ports": vast.exposed_ports(env), "disk_gb": data.get("recommended_disk_space")})
    return found


def offer_filters(endpoint: dict, template: dict) -> dict:
    filters = template_filters(template)
    if endpoint.get("gpu_ram_gb"):
        filters["gpu_ram"] = {"gte": float(endpoint["gpu_ram_gb"]) * 1000}
    if endpoint.get("max_price"):
        filters["dph_total"] = {"lte": float(endpoint["max_price"])}
    if endpoint.get("min_reliability"):
        filters["reliability"] = {"gte": float(endpoint["min_reliability"])}
    disk = endpoint.get("disk_gb") or template.get("recommended_disk_space") or 40
    filters["disk_space"] = {"gte": float(disk)}
    return filters


def check_health(url: str, token: str, timeout: float = 8) -> str:
    """'ready', 'loading' or 'unauthorized' for the server at url."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read(4096)
    except urllib.error.HTTPError as exc:
        return "unauthorized" if exc.code in (401, 403) else "loading"
    except (urllib.error.URLError, OSError):
        return "loading"
    try:
        status = json.loads(body).get("status", "ok")
    except (ValueError, AttributeError):
        status = "ok"
    return "ready" if status in ("ok", True) else "loading"  # Open WebUI answers {"status": true}


@dataclass
class Runtime:
    """What the launcher knows about one endpoint right now."""
    status: str = "stopped"  # stopped, searching, starting, loading, ready, stopping, error
    message: str = ""
    instance_id: int | None = None
    token: str = ""
    ip: str = ""
    public_port: int | None = None
    ports: dict = field(default_factory=dict)  # container port -> public port
    price: float = 0.0
    started_at: float = 0.0
    rented_at: float = 0.0
    last_used: float = 0.0
    error_at: float = 0.0
    active: int = 0  # proxied requests in flight
    gpu: str = ""
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def link(self, port: int) -> str:
        """Browser link to a port behind the instance's auth proxy (the token logs you in)."""
        public = self.ports.get(port)
        return f"http://{self.ip}:{public}/?token={self.token}" if self.ip and public and self.token else ""

    def public(self) -> dict:
        hours = (time.time() - self.rented_at) / 3600 if self.rented_at else 0
        return {"status": self.status, "message": self.message, "instance_id": self.instance_id,
                "portal": self.link(PORTAL_PORT) if self.status in ("loading", "ready") else "",
                "address": f"{self.ip}:{self.public_port}" if self.ip and self.public_port else "",
                "price": round(self.price, 3), "gpu": self.gpu,
                "running_minutes": round(hours * 60, 1), "cost": round(hours * self.price, 3),
                "idle_minutes": round((time.time() - self.last_used) / 60, 1) if self.last_used else None}


class Manager:
    def __init__(self, store: Store, client_factory=vast.VastClient, health=check_health,
                 clock=time.time):
        self.store = store
        self.client_factory = client_factory
        self.health = health
        self.clock = clock
        self.runtimes: dict[str, Runtime] = {}
        self._restore()

    # -- helpers ------------------------------------------------------------
    def config(self) -> dict:
        return self.store.config()

    def client(self) -> vast.VastClient:
        return self.client_factory(self.config().get("api_key", ""))

    def endpoint(self, name: str) -> dict | None:
        return next((e for e in self.config()["endpoints"] if e["name"] == name), None)

    def runtime(self, name: str) -> Runtime:
        return self.runtimes.setdefault(name, Runtime())

    def _persist(self) -> None:
        self.store.save_state({name: {"instance_id": rt.instance_id, "token": rt.token,
                                      "rented_at": rt.rented_at}
                               for name, rt in self.runtimes.items() if rt.instance_id})

    def _restore(self) -> None:
        for name, saved in self.store.state().items():
            rt = self.runtime(name)
            rt.instance_id = saved.get("instance_id")
            rt.token = saved.get("token", "")
            rt.rented_at = saved.get("rented_at") or self.clock()
            rt.last_used = self.clock()
            rt.status = "starting"
            rt.message = "Reattaching to the running instance"

    def target(self, name: str) -> tuple[str, str] | None:
        """(base URL, token) of a ready endpoint, else None."""
        rt = self.runtimes.get(name)
        if rt and rt.status == "ready" and rt.ip and rt.public_port:
            return f"http://{rt.ip}:{rt.public_port}", rt.token
        return None

    def touch(self, name: str) -> None:
        self.runtime(name).last_used = self.clock()

    def status(self) -> dict:
        config = self.config()
        def entry(e):
            rt = self.runtime(e["name"])
            info = rt.public()
            info["open"] = rt.link(int(e["port"])) if e["kind"] == "ui" and rt.status == "ready" else ""
            return dict(e, runtime=info)
        return {"endpoints": [entry(e) for e in config["endpoints"]], "console": CONSOLE_URL,
                "has_key": bool(config.get("api_key")), "listen_port": config.get("listen_port", 8800),
                "destroy_on_exit": config.get("destroy_on_exit", True)}

    # -- start / stop ---------------------------------------------------------
    def account_templates(self) -> list[dict]:
        """The account's own vast.ai templates, each with a ready endpoint preset."""
        used = {e["template"] for e in self.config()["endpoints"]}
        names = {e["name"] for e in self.config()["endpoints"]}
        found = []
        for t in self.client().my_templates():
            hash_id = t.get("hash_id")
            if not hash_id:
                continue
            ref = VAST_PREFIX + hash_id
            env = template_env(t)
            preset = preset_for(ref, t, name=slug(t.get("name") or hash_id))
            while preset["name"] in names or preset["name"] in ("api", "static"):
                preset["name"] = (preset["name"][:28] + "-2")
            found.append({"ref": ref, "name": t.get("name") or hash_id,
                          "image": f"{t.get('image', '')}:{t.get('tag') or 'latest'}",
                          "private": t.get("private"), "ports": vast.exposed_ports(env),
                          "disk_gb": t.get("recommended_disk_space"), "used": ref in used, "preset": preset})
        return sorted(found, key=lambda t: t["name"].lower())

    def missing_presets(self) -> list[dict]:
        """Repo templates no endpoint uses yet."""
        config = self.config()
        used = {e["template"] for e in config["endpoints"]}
        names = {e["name"] for e in config["endpoints"]}
        missing = []
        for preset in repo_presets():
            if preset["template"] in used:
                continue
            while preset["name"] in names:
                preset["name"] += "-2"
            names.add(preset["name"])
            missing.append(preset)
        return missing

    def offers(self, name: str, limit: int = 5) -> list[dict]:
        endpoint = self.endpoint(name)
        if not endpoint:
            raise vast.VastError(f"No endpoint named {name!r}")
        client = self.client()
        template = load_template(endpoint["template"], client)
        return client.search_offers(offer_filters(endpoint, template), limit=limit)

    def start(self, name: str) -> Runtime:
        """Rent an instance for the endpoint (returns at once; the monitor finishes the start)."""
        endpoint = self.endpoint(name)
        if not endpoint:
            raise vast.VastError(f"No endpoint named {name!r}")
        rt = self.runtime(name)
        with rt.lock:
            if rt.status in ("searching", "starting", "loading", "ready"):
                return rt
            rt.status, rt.message = "searching", "Looking for the cheapest matching GPU"
        threading.Thread(target=self._rent, args=(name, endpoint), daemon=True).start()
        return rt

    def _rent(self, name: str, endpoint: dict) -> None:
        rt = self.runtime(name)
        try:
            client = self.client()
            template = load_template(endpoint["template"], client)
            from_vast = endpoint["template"].startswith(VAST_PREFIX)
            offers = client.search_offers(offer_filters(endpoint, template), limit=5)
            if not offers:
                raise vast.VastError(f"No offer under ${endpoint['max_price']}/h matches; raise the max price")
            # A vast.ai template keeps its own env (vast.ai merges ours in);
            # a repo template is sent whole.
            env = {} if from_vast else template_env(template)
            token = secrets.token_urlsafe(24)
            env["OPEN_BUTTON_TOKEN"] = token
            # The instance destroys itself if nothing uses it for a while, even if
            # this launcher is closed or the computer sleeps (idle-watchdog.sh).
            # UI endpoints are used in the browser, past the launcher: there the
            # watchdog is the idle stop. For API endpoints it is the backup.
            backup = 0 if endpoint.get("kind") == "ui" else 15
            env["IDLE_STOP_MIN"] = str(int(endpoint["idle_minutes"]) + backup)
            env.update({k: str(v) for k, v in (endpoint.get("extra_env") or {}).items()})
            disk = endpoint.get("disk_gb") or template.get("recommended_disk_space") or 40
            last_error = None
            for offer in offers[:3]:  # an offer can be taken between search and rent
                try:
                    if from_vast:
                        instance_id = client.rent(offer["id"], env=env, disk=disk, label=LABEL_PREFIX + name,
                                                  template_hash=endpoint["template"][len(VAST_PREFIX):])
                    else:
                        instance_id = client.rent(
                            offer["id"], image=f"{template['image']}:{template.get('tag') or 'latest'}", env=env,
                            disk=disk, onstart=template.get("onstart", ""), runtype=vast.runtype_for(template),
                            label=LABEL_PREFIX + name)
                    break
                except vast.VastError as exc:
                    last_error = exc
            else:
                raise last_error or vast.VastError("Could not rent an offer")
            with rt.lock:
                now = self.clock()
                rt.instance_id, rt.token, rt.rented_at, rt.last_used = instance_id, token, now, now
                rt.started_at = now
                rt.price = float(offer.get("dph_total") or 0)
                rt.gpu = f"{offer.get('num_gpus', 1)}x {offer.get('gpu_name', '')}".strip()
                rt.status, rt.message = "starting", "Instance rented, waiting for it to boot"
            self._persist()
        except Exception as exc:  # shown in the UI
            with rt.lock:
                rt.status, rt.message, rt.error_at = "error", str(exc), self.clock()

    def stop(self, name: str, reason: str = "Stopped") -> None:
        rt = self.runtime(name)
        with rt.lock:
            instance_id = rt.instance_id
            rt.status, rt.message = "stopping", reason
        if instance_id:
            try:
                self.client().destroy(instance_id)
            except vast.VastError as exc:
                with rt.lock:
                    rt.status, rt.message = "error", f"Destroy failed, check vast.ai: {exc}"
                return
        with rt.lock:
            self.runtimes[name] = Runtime(status="stopped", message=reason)
        self._persist()

    def stop_all(self, reason: str) -> None:
        for name, rt in list(self.runtimes.items()):
            if rt.instance_id:
                self.stop(name, reason)

    # -- monitor ---------------------------------------------------------------
    def tick(self) -> None:
        """One round of checks; the launcher calls this every few seconds."""
        for endpoint in self.config()["endpoints"]:
            name = endpoint["name"]
            rt = self.runtimes.get(name)
            if not rt or not rt.instance_id or rt.status in ("stopping", "searching"):
                continue
            try:
                self._check(name, endpoint, rt)
            except vast.VastError as exc:
                rt.message = f"vast.ai check failed: {exc}"

    def _check(self, name: str, endpoint: dict, rt: Runtime) -> None:
        now = self.clock()
        if rt.rented_at and now - rt.rented_at > float(endpoint["max_hours"]) * 3600:
            return self.stop(name, f"Stopped after the {endpoint['max_hours']} h limit")
        if rt.status == "ready" and endpoint.get("kind") != "ui":
            idle = (now - rt.last_used) / 60
            if rt.active == 0 and idle >= float(endpoint["idle_minutes"]):
                return self.stop(name, f"Stopped after {endpoint['idle_minutes']} min without requests")
        instance = self.client().instance(rt.instance_id)
        if instance is None:
            self.runtimes[name] = Runtime(status="stopped", message="The instance is gone on vast.ai")
            return self._persist()
        rt.price = float(instance.get("dph_total") or rt.price)
        rt.gpu = rt.gpu or f"{instance.get('num_gpus', 1)}x {instance.get('gpu_name', '')}"
        actual = instance.get("actual_status") or ""
        if actual in ("exited", "stopped", "offline") and instance.get("intended_status") != "running":
            return self.stop(name, f"The instance is {actual} on vast.ai")
        ip = instance.get("public_ipaddr") or ""
        port = vast.mapped_port(instance, int(endpoint["port"]))
        if actual != "running" or not ip or not port:
            rt.status = "starting"
            rt.message = instance.get("status_msg") or f"Instance {actual or 'loading'}"
            return self._check_timeout(name, endpoint, rt, now)
        rt.ip, rt.public_port = ip.strip(), port
        rt.ports = {p: vast.mapped_port(instance, p) for p in (PORTAL_PORT, int(endpoint["port"]))
                    if vast.mapped_port(instance, p)}
        url = f"http://{rt.ip}:{port}{endpoint['health']}"
        result = self.health(url, rt.token)
        if result == "unauthorized" and instance.get("jupyter_token") and instance["jupyter_token"] != rt.token:
            # Some images replace OPEN_BUTTON_TOKEN with their own; vast reports it here.
            if self.health(url, instance["jupyter_token"]) != "unauthorized":
                rt.token = instance["jupyter_token"]
                self._persist()
                result = self.health(url, rt.token)
        if result == "ready":
            if rt.status != "ready":
                rt.last_used = now  # idle time counts from the moment it is ready
            rt.status, rt.message = "ready", "Ready"
        elif result == "unauthorized":
            rt.status, rt.message = "error", "The server refuses the token (check OPEN_BUTTON_TOKEN in the template)"
        else:
            rt.status, rt.message = "loading", "Server is up, loading the model (first start downloads it)"
            self._check_timeout(name, endpoint, rt, now)

    def _check_timeout(self, name: str, endpoint: dict, rt: Runtime, now: float) -> None:
        if now - rt.rented_at > float(endpoint["ready_timeout_minutes"]) * 60:
            self.stop(name, f"Not ready after {endpoint['ready_timeout_minutes']} min, destroyed it")

    def orphans(self) -> list[dict]:
        """Instances on the account that no endpoint is tracking."""
        tracked = {rt.instance_id for rt in self.runtimes.values() if rt.instance_id}
        found = []
        for inst in self.client().instances():
            if inst.get("id") in tracked:
                continue
            found.append({"id": inst.get("id"), "label": inst.get("label") or "",
                          "status": inst.get("actual_status"), "gpu": inst.get("gpu_name"),
                          "price": inst.get("dph_total")})
        return found
