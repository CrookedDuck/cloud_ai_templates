"""Small client for the vast.ai REST API (https://console.vast.ai/api/v0).

Only the calls the launcher needs: search offers, rent, show, stop, destroy,
list instances and the account balance. Standard library only.
"""
from __future__ import annotations

import json
import shlex
import urllib.error
import urllib.request

API = "https://console.vast.ai/api/v0"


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
    """vast.ai's launch-mode string for a template definition (as the CLI builds it)."""
    if template.get("runtype") == "args":
        return "args"
    if template.get("runtype") == "jupyter":
        return "jupyter_direc ssh_direc ssh_proxy" if template.get("jup_direct", True) else "jupyter_proxy ssh_proxy"
    return "ssh_direc ssh_proxy" if template.get("ssh_direct", True) else "ssh_proxy"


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
            "external": {"eq": False}, "type": "on-demand",
            "order": [["dph_total", "asc"]], "limit": limit,
        }
        query.update(filters)
        return self._call("POST", "/bundles/", query).get("offers", [])

    def rent(self, offer_id: int, *, image: str, env: dict, disk: float, onstart: str = "",
             runtype: str = "jupyter_direc ssh_direc ssh_proxy", label: str = "") -> int:
        body = {"client_id": "me", "image": image, "env": env, "disk": disk,
                "onstart": onstart, "runtype": runtype, "label": label}
        answer = self._call("PUT", f"/asks/{offer_id}/", body)
        if not answer.get("success") or not answer.get("new_contract"):
            raise VastError(f"vast.ai did not rent offer {offer_id}: {answer}")
        return int(answer["new_contract"])

    # -- instances --------------------------------------------------------
    def instance(self, instance_id: int) -> dict | None:
        try:
            answer = self._call("GET", f"/instances/{instance_id}/")
        except VastError as exc:
            if "HTTP 404" in str(exc):
                return None
            raise
        found = answer.get("instances")
        if isinstance(found, list):
            found = found[0] if found else None
        return found or None

    def instances(self) -> list[dict]:
        return self._call("GET", "/instances/").get("instances", [])

    def destroy(self, instance_id: int) -> None:
        self._call("DELETE", f"/instances/{instance_id}/")

    def stop(self, instance_id: int) -> None:
        self._call("PUT", f"/instances/{instance_id}/", {"state": "stopped"})

    def balance(self) -> float | None:
        user = self._call("GET", "/users/current/")
        credit = user.get("credit")
        return float(credit) if credit is not None else None
