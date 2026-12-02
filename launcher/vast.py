"""Small client for the vast.ai REST API (https://docs.vast.ai/api-reference).

Only the calls the launcher needs: search offers, rent, show, stop, destroy,
list instances and the account balance. Standard library only.

Paths follow the API reference as of 2026-12: the instance list is v1
(GET /api/v1/instances, paged; v0 answers 410 deprecated_endpoint), the
other calls are still v0, all without a trailing slash.
"""
from __future__ import annotations

import json
import re
import shlex
import urllib.error
import urllib.parse
import urllib.request

API = "https://console.vast.ai/api"


class VastError(RuntimeError):
    pass


def parse_docker_options(options: str) -> dict:
    """Turn a template's docker-options string into the env dict the API wants.

    '-p 8010:8010 -e A=b -e C="d e"' -> {'-p 8010:8010': '1', 'A': 'b', 'C': 'd e'}
    (the same shape the vastai CLI sends).
    """
    env: dict[str, str] = {}
    parts = shlex.split(options or "")
    i = 0
    while i < len(parts):
        flag = parts[i]
        value = parts[i + 1] if i + 1 < len(parts) else ""
        if flag == "-p" and value:
            env[f"-p {value}"] = "1"
            i += 2
        elif flag == "-e" and "=" in value:
            key, _, val = value.partition("=")
            env[key] = val
            i += 2
        else:
            i += 1
    return env


def runtype_for(template: dict) -> str:
    """The create-instance runtype for a template definition.

    The API takes one of: ssh, jupyter, args, ssh_proxy, ssh_direct,
    jupyter_proxy, jupyter_direct.
    """
    if template.get("runtype") == "args":
        return "args"
    if template.get("runtype") == "jupyter":
        return "jupyter_direct" if template.get("jup_direct", True) else "jupyter_proxy"
    return "ssh_direct" if template.get("ssh_direct", True) else "ssh_proxy"


def docker_options(env: dict) -> str:
    """The env dict from parse_docker_options back into the string the API takes.

    {'-p 8010:8010': '1', 'A': 'b c'} -> '-p 8010:8010 -e A="b c"'
    """
    parts = []
    for key, value in env.items():
        if key.startswith("-p "):
            parts.append(key)
            continue
        value = str(value)
        if value == "" or re.search(r'[\s"|;&<>$`\\\']', value):
            value = '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
        parts.append(f"-e {key}={value}")
    return " ".join(parts)


def exposed_ports(env: dict) -> list[int]:
    ports = []
    for key in env:
        if key.startswith("-p "):
            inner = key[3:].split(":")[-1].split("/")[0]
            if inner.isdigit():
                ports.append(int(inner))
    return ports


def mapped_port(instance: dict, port: int) -> int | None:
    """The public port vast.ai maps to the container's `port`, once known."""
    for key in (f"{port}/tcp", str(port)):
        bindings = (instance.get("ports") or {}).get(key)
        if bindings:
            host_port = bindings[0].get("HostPort")
            if host_port and str(host_port).isdigit():
                return int(host_port)
    return None


class VastClient:
    def __init__(self, api_key: str, base: str = API, timeout: float = 30):
        self.api_key = api_key
        self.base = base.rstrip("/")
        self.timeout = timeout

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        if not self.api_key:
            raise VastError("No vast.ai API key set (Settings)")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
                     "Accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")[:400]
            raise VastError(f"vast.ai {method} {path}: HTTP {exc.code} {detail}") from exc
        except urllib.error.URLError as exc:
            raise VastError(f"vast.ai unreachable: {exc.reason}") from exc
        return json.loads(raw) if raw else {}

    # -- offers -----------------------------------------------------------
    def search_offers(self, filters: dict, limit: int = 10) -> list[dict]:
        query = {
            "verified": {"eq": True}, "rentable": {"eq": True}, "rented": {"eq": False},
            "external": {"eq": False}, "type": "ondemand",
            "order": [["dph_total", "asc"]], "limit": limit,
        }
        query.update(filters)
        offers = self._call("POST", "/v0/bundles", query).get("offers", [])
        return offers if isinstance(offers, list) else [offers]

    def rent(self, offer_id: int, *, image: str = "", env: dict, disk: float, onstart: str = "",
             runtype: str = "jupyter_direct", label: str = "", template_hash: str = "") -> int:
        """Rent an offer. With template_hash, vast.ai takes image, ports, onstart and
        launch mode from that template and merges env into the template's env."""
        if template_hash:
            body = {"template_hash_id": template_hash, "env": docker_options(env), "disk": disk, "label": label}
        else:
            body = {"image": image, "env": docker_options(env), "disk": disk,
                    "onstart": onstart, "runtype": runtype, "label": label}
        answer = self._call("PUT", f"/v0/asks/{offer_id}", body)
        if not answer.get("success") or not answer.get("new_contract"):
            raise VastError(f"vast.ai did not rent offer {offer_id}: {answer}")
        return int(answer["new_contract"])

    # -- instances --------------------------------------------------------
    def instance(self, instance_id: int) -> dict | None:
        try:
            answer = self._call("GET", f"/v0/instances/{instance_id}")
        except VastError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise
        found = answer.get("instances")
        if isinstance(found, list):
            found = found[0] if found else None
        return found or None

    def instances(self) -> list[dict]:
        found, token = [], None
        for _ in range(40):  # 25 per page; 1000 instances is plenty
            query = {"limit": 25, **({"after_token": token} if token else {})}
            page = self._call("GET", "/v1/instances?" + urllib.parse.urlencode(query))
            found.extend(page.get("instances") or [])
            token = page.get("next_token")
            if not token:
                break
        return found

    def destroy(self, instance_id: int) -> None:
        self._call("DELETE", f"/v0/instances/{instance_id}")

    def stop(self, instance_id: int) -> None:
        self._call("PUT", f"/v0/instances/{instance_id}", {"state": "stopped"})

    # -- templates ----------------------------------------------------------
    def _templates(self, filters: dict) -> list[dict]:
        query = urllib.parse.urlencode({"select_filters": json.dumps(filters), "select_cols": json.dumps(["*"])})
        return self._call("GET", "/v0/template?" + query).get("templates") or []

    def my_templates(self) -> list[dict]:
        """Templates this account created, private ones included.

        Template search returns public templates too, so it is narrowed to the
        account's own id (creator_id)."""
        user_id = self._call("GET", "/v0/users/current").get("id")
        if user_id is None:
            raise VastError("vast.ai did not say which account this key belongs to")
        found = self._templates({"creator_id": {"eq": user_id}})
        return [t for t in found if t.get("creator_id") in (None, user_id)]

    def template(self, hash_id: str) -> dict | None:
        found = self._templates({"hash_id": {"eq": hash_id}})
        return found[0] if found else None

    def balance(self) -> float | None:
        user = self._call("GET", "/v0/users/current")
        # "credit" is the prepaid credit the console shows (and the official CLI
        # reads). "balance" is a different number, so it is only a fallback.
        credit = user.get("credit", user.get("balance"))
        return float(credit) if credit is not None else None
