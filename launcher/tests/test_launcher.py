"""Tests for the launcher with a fake vast.ai client and a fake model server.

    python -m unittest discover -s launcher/tests
"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import endpoints  # noqa: E402
import launcher  # noqa: E402
import vast  # noqa: E402


class FakeVast:
    """Stands in for VastClient; shares state between instances via the class."""
    offers = []
    rented = []
    destroyed = []
    instances_by_id = {}

    def __init__(self, api_key):
        self.api_key = api_key

    def search_offers(self, filters, limit=10):
        FakeVast.last_filters = filters
        return FakeVast.offers

    def rent(self, offer_id, **kwargs):
        FakeVast.rented.append((offer_id, kwargs))
        return 4242

    def instance(self, instance_id):
        return FakeVast.instances_by_id.get(instance_id)

    def instances(self):
        return list(FakeVast.instances_by_id.values())

    def destroy(self, instance_id):
        FakeVast.destroyed.append(instance_id)
        FakeVast.instances_by_id.pop(instance_id, None)

    def balance(self):
        return 12.5

    account_templates = [{
        "hash_id": "h0mellm", "name": "My Qwen API", "creator_id": 31, "private": True, "image": "vastai/llama-cpp",
        "tag": "x", "env": "-p 1111:1111 -p 8000:8000 -e LLAMA_MODEL=m", "recommended_disk_space": 50,
        "extra_filters": '{"gpu_ram": {"gte": 24000}}'}]

    def my_templates(self):
        return FakeVast.account_templates

    def template(self, hash_id):
        return next((t for t in FakeVast.account_templates if t["hash_id"] == hash_id), None)


class Upstream(BaseHTTPRequestHandler):
    """A model server behind a Bearer token, like the vast.ai auth proxy."""
    token = ""
    seen = []

    def log_message(self, *args):
        pass

    def reply(self, code, payload):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Authorization") != f"Bearer {Upstream.token}":
            return self.reply(401, {"error": "token"})
        Upstream.seen.append(("GET", self.path, None))
        self.reply(200, {"status": "ok"} if self.path == "/health" else {"path": self.path})

    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {Upstream.token}":
            return self.reply(401, {"error": "token"})
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        Upstream.seen.append(("POST", self.path, body))
        self.reply(200, {"echo": body.decode(), "path": self.path})


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


class LauncherTest(unittest.TestCase):
    def setUp(self):
        FakeVast.offers = [{"id": 7, "dph_total": 0.21, "gpu_name": "RTX 3090", "num_gpus": 1}]
        FakeVast.rented, FakeVast.destroyed, FakeVast.instances_by_id = [], [], {}
        Upstream.seen = []
        self.home = tempfile.TemporaryDirectory()
        self.store = endpoints.Store(Path(self.home.name))
        config = self.store.config()
        config["api_key"] = "k"
        self.store.save_config(config)
        self.clock = Clock()
        self.manager = endpoints.Manager(self.store, client_factory=FakeVast, clock=self.clock)
        self.upstream = serve(Upstream)
        self.server = serve(launcher.make_handler(self.manager))
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.upstream.shutdown()
        self.home.cleanup()

    def request(self, path, data=None, method=None):
        req = urllib.request.Request(self.base + path, data=data, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                return res.status, json.loads(res.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def rent_and_boot(self, name="llm"):
        self.manager._rent(name, self.manager.endpoint(name))
        token = self.manager.runtime(name).token
        Upstream.token = token
        port = self.upstream.server_address[1]
        container_port = self.manager.endpoint(name)["port"]
        FakeVast.instances_by_id[4242] = {
            "id": 4242, "actual_status": "running", "intended_status": "running", "public_ipaddr": "127.0.0.1",
            "dph_total": 0.21, "gpu_name": "RTX 3090", "num_gpus": 1,
            "ports": {f"{container_port}/tcp": [{"HostIp": "0.0.0.0", "HostPort": str(port)}],
                      "1111/tcp": [{"HostIp": "0.0.0.0", "HostPort": "41111"}]}}
        self.manager.tick()

    # -- vast helpers ------------------------------------------------------------
    def test_docker_options_parse_like_the_cli(self):
        env = vast.parse_docker_options('-p 1111:1111 -p 8010:8010 -e A=b -e PORTAL_CONFIG="x:1|y:2" -e E=')
        self.assertEqual(env, {"-p 1111:1111": "1", "-p 8010:8010": "1", "A": "b", "PORTAL_CONFIG": "x:1|y:2", "E": ""})
        self.assertEqual(vast.exposed_ports(env), [1111, 8010])

    def test_every_template_in_the_repo_parses(self):
        templates = endpoints.list_templates()
        self.assertTrue(any(t["file"] == "template-music-structure.json" and 8010 in t["ports"] for t in templates))
        self.assertTrue(any(t["file"] == "template-llm-api-24gb.json" and 8000 in t["ports"] for t in templates))

    def test_template_outside_repo_is_refused(self):
        with self.assertRaises(vast.VastError):
            endpoints.load_template("../etc/passwd")

    # -- lifecycle ------------------------------------------------------------------
    def test_start_rents_with_token_and_filters(self):
        self.manager._rent("audio", self.manager.endpoint("audio"))
        offer_id, kwargs = FakeVast.rented[0]
        self.assertEqual(offer_id, 7)
        self.assertEqual(kwargs["env"]["OPEN_BUTTON_TOKEN"], self.manager.runtime("audio").token)
        self.assertEqual(kwargs["env"]["IDLE_STOP_MIN"], "30")
        self.assertIn("-p 8010:8010", kwargs["env"])
        self.assertEqual(kwargs["label"], "vast-launcher:audio")
        self.assertEqual(FakeVast.last_filters["dph_total"], {"lte": 0.35})
        self.assertEqual(FakeVast.last_filters["gpu_ram"], {"gte": 8000})  # from the template
        self.assertEqual(self.manager.runtime("audio").status, "starting")
        self.assertTrue(json.loads(self.store.state_path.read_text())["audio"]["token"])

    def test_no_offer_is_an_error_not_a_rental(self):
        FakeVast.offers = []
        self.manager._rent("llm", self.manager.endpoint("llm"))
        self.assertEqual(self.manager.runtime("llm").status, "error")
        self.assertIn("raise the max price", self.manager.runtime("llm").message)
        self.assertEqual(FakeVast.rented, [])

    def test_becomes_ready_and_proxies_with_token(self):
        self.rent_and_boot()
        self.assertEqual(self.manager.runtime("llm").status, "ready")
        code, answer = self.request("/llm/v1/chat/completions?x=1", data=b'{"hi": 1}')
        self.assertEqual(code, 200)
        self.assertEqual(answer, {"echo": '{"hi": 1}', "path": "/v1/chat/completions?x=1"})
        code, answer = self.request("/llm/v1/models")
        self.assertEqual(answer, {"path": "/v1/models"})

    def test_request_to_stopped_endpoint_auto_starts(self):
        code, answer = self.request("/audio/health")
        self.assertEqual(code, 503)
        self.assertIn("Starting audio", answer["error"])
        for _ in range(50):
            if FakeVast.rented:
                break
            threading.Event().wait(0.02)
        self.assertEqual(FakeVast.rented[0][0], 7)

    def test_idle_endpoint_is_destroyed(self):
        self.rent_and_boot()
        self.clock.now += 14 * 60
        self.manager.tick()
        self.assertEqual(self.manager.runtime("llm").status, "ready")
        self.clock.now += 2 * 60
        self.manager.tick()
        self.assertEqual(FakeVast.destroyed, [4242])
        self.assertEqual(self.manager.runtime("llm").status, "stopped")
        self.assertEqual(json.loads(self.store.state_path.read_text()), {})

    def test_request_in_flight_keeps_it_alive(self):
        self.rent_and_boot()
        self.manager.runtime("llm").active = 1
        self.clock.now += 60 * 60
        self.manager.tick()
        self.assertEqual(FakeVast.destroyed, [])

    def test_not_ready_in_time_is_destroyed(self):
        self.manager._rent("llm", self.manager.endpoint("llm"))
        FakeVast.instances_by_id[4242] = {"id": 4242, "actual_status": "loading", "status_msg": "pulling image"}
        self.manager.tick()
        self.assertEqual(self.manager.runtime("llm").message, "pulling image")
        self.clock.now += 41 * 60
        self.manager.tick()
        self.assertEqual(FakeVast.destroyed, [4242])

    def test_hard_limit(self):
        self.rent_and_boot()
        self.clock.now += 7 * 3600
        self.manager.runtime("llm").last_used = self.clock.now
        self.manager.tick()
        self.assertEqual(FakeVast.destroyed, [4242])

    def test_fallback_to_vast_reported_token(self):
        self.manager._rent("llm", self.manager.endpoint("llm"))
        Upstream.token = "image-made-token"
        FakeVast.instances_by_id[4242] = {
            "id": 4242, "actual_status": "running", "public_ipaddr": "127.0.0.1", "jupyter_token": "image-made-token",
            "ports": {"8000/tcp": [{"HostPort": str(self.upstream.server_address[1])}]}}
        self.manager.tick()
        self.assertEqual(self.manager.runtime("llm").status, "ready")
        self.assertEqual(self.manager.runtime("llm").token, "image-made-token")

    def test_vanished_instance_resets(self):
        self.rent_and_boot()
        FakeVast.instances_by_id.clear()
        self.manager.tick()
        self.assertEqual(self.manager.runtime("llm").status, "stopped")

    def test_restart_reattaches_from_state(self):
        self.rent_and_boot()
        again = endpoints.Manager(self.store, client_factory=FakeVast, clock=self.clock)
        again.tick()
        self.assertEqual(again.runtime("llm").status, "ready")
        self.assertEqual(again.runtime("llm").token, Upstream.token)

    def test_stop_all_on_exit(self):
        self.rent_and_boot()
        self.manager.stop_all("closing")
        self.assertEqual(FakeVast.destroyed, [4242])

    # -- repo templates and browser UIs ------------------------------------------------
    def test_every_repo_template_has_a_preset(self):
        presets = {e["template"]: e for e in self.manager.config()["endpoints"]}
        self.assertEqual(set(presets), {p.name for p in endpoints.REPO.glob("template-*.json")})
        comfy = presets["template-anime-video.json"]
        self.assertEqual((comfy["kind"], comfy["port"], comfy["health"], comfy["name"]),
                         ("ui", 8188, "/system_stats", "anime-video"))
        chat = presets["template-llm-chat-24gb.json"]
        self.assertEqual((chat["kind"], chat["port"]), ("ui", 7500))
        api48 = presets["template-llm-api-48gb.json"]
        self.assertEqual((api48["kind"], api48["port"], api48["max_price"]), ("api", 8000, 0.9))
        self.assertEqual(presets["template-music-structure.json"]["max_price"], 0.35)

    def test_missing_presets_after_old_config(self):
        config = self.store.config()
        config["endpoints"] = [e for e in config["endpoints"] if e["name"] in ("audio", "llm")]
        self.store.save_config(config)
        code, missing = self.request("/api/presets")
        self.assertEqual(len(missing), len(list(endpoints.REPO.glob("template-*.json"))) - 2)
        self.assertNotIn("template-llm-api-24gb.json", [m["template"] for m in missing])

    def test_ui_endpoint_gets_open_and_portal_links_and_no_launcher_idle_stop(self):
        self.rent_and_boot("anime-studio")
        rent_env = FakeVast.rented[0][1]["env"]
        self.assertEqual(rent_env["IDLE_STOP_MIN"], "30")  # the watchdog is the idle stop here
        code, status = self.request("/api/status")
        info = next(e for e in status["endpoints"] if e["name"] == "anime-studio")["runtime"]
        token = self.manager.runtime("anime-studio").token
        self.assertEqual(info["status"], "ready")
        self.assertEqual(info["open"], f"http://127.0.0.1:{self.upstream.server_address[1]}/?token={token}")
        self.assertEqual(info["portal"], f"http://127.0.0.1:41111/?token={token}")
        self.clock.now += 5 * 3600
        self.manager.tick()
        self.assertEqual(FakeVast.destroyed, [])
        code, answer = self.request("/anime-studio/prompt", data=b"{}")
        self.assertEqual(code, 400)
        self.assertIn("Open button", answer["error"])

    def test_api_endpoint_has_no_open_link(self):
        self.rent_and_boot()
        code, status = self.request("/api/status")
        info = next(e for e in status["endpoints"] if e["name"] == "llm")["runtime"]
        self.assertEqual(info["open"], "")
        self.assertTrue(info["portal"])

    def test_open_webui_health_answer_counts_as_ready(self):
        class WebUI(Upstream):
            def do_GET(self):
                self.reply(200, {"status": True})
        server = serve(WebUI)
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/health"
            self.assertEqual(endpoints.check_health(url, "t"), "ready")
        finally:
            server.shutdown()

    # -- the account's own vast.ai templates --------------------------------------------
    def test_account_templates_listed_with_presets(self):
        code, found = self.request("/api/vast-templates")
        self.assertEqual(code, 200)
        t = found[0]
        self.assertEqual((t["ref"], t["name"], t["private"], t["ports"], t["used"]),
                         ("vast:h0mellm", "My Qwen API", True, [1111, 8000], False))
        self.assertEqual((t["preset"]["name"], t["preset"]["kind"], t["preset"]["port"], t["preset"]["max_price"]),
                         ("my-qwen-api", "api", 8000, 0.6))

    def test_endpoint_from_vast_template_rents_by_hash(self):
        config = self.store.config()
        code, found = self.request("/api/vast-templates")
        config["endpoints"].append(found[0]["preset"])
        body = json.dumps({"endpoints": config["endpoints"]}).encode()
        code, answer = self.request("/api/settings", data=body)
        self.assertEqual(code, 200, answer)
        self.manager._rent("my-qwen-api", self.manager.endpoint("my-qwen-api"))
        self.assertEqual(self.manager.runtime("my-qwen-api").status, "starting")
        offer_id, kwargs = FakeVast.rented[0]
        self.assertEqual(kwargs["template_hash"], "h0mellm")
        self.assertEqual(set(kwargs["env"]), {"OPEN_BUTTON_TOKEN", "IDLE_STOP_MIN"})  # vast.ai merges the rest
        self.assertEqual(kwargs["disk"], 50)
        self.assertEqual(FakeVast.last_filters["gpu_ram"], {"gte": 24000})  # from the JSON-string filters
        code, found = self.request("/api/vast-templates")
        self.assertTrue(found[0]["used"])

    def test_deleted_vast_template_is_a_clear_error(self):
        endpoint = dict(endpoints.ENDPOINT_DEFAULTS, name="gone", template="vast:nothere")
        self.manager._rent("gone", endpoint)
        self.assertIn("not found", self.manager.runtime("gone").message)

    def test_bad_vast_ref_refused(self):
        body = json.dumps({"endpoints": [{"name": "x", "template": "vast:../../etc"}]}).encode()
        code, answer = self.request("/api/settings", data=body)
        self.assertEqual(code, 400)

    # -- launcher API -----------------------------------------------------------------
    def test_status_and_orphans(self):
        FakeVast.instances_by_id[99] = {"id": 99, "label": "manual", "actual_status": "running"}
        code, status = self.request("/api/status")
        names = [e["name"] for e in status["endpoints"]]
        self.assertEqual(names[:2], ["audio", "llm"])
        self.assertEqual(len(names), len(list(endpoints.REPO.glob("template-*.json"))))
        self.assertEqual(status["console"], "https://cloud.vast.ai/instances/")
        code, account = self.request("/api/account")
        self.assertEqual(account["balance"], 12.5)
        self.assertEqual([o["id"] for o in account["untracked"]], [99])

    def test_settings_validation(self):
        bad = json.dumps({"endpoints": [{"name": "api", "template": "template-llm-api-24gb.json"}]}).encode()
        code, answer = self.request("/api/settings", data=bad)
        self.assertEqual(code, 400)
        good = json.dumps({"endpoints": [{"name": "llm48", "template": "template-llm-api-48gb.json", "port": "8000"}]}).encode()
        code, answer = self.request("/api/settings", data=good)
        self.assertEqual(code, 200)
        self.assertEqual(self.store.config()["endpoints"][0]["port"], 8000)

    def test_cannot_remove_running_endpoint(self):
        self.rent_and_boot()
        body = json.dumps({"endpoints": [{"name": "audio", "template": "template-music-structure.json"}]}).encode()
        code, answer = self.request("/api/settings", data=body)
        self.assertEqual(code, 400)
        self.assertIn("llm", answer["error"])

    def test_cross_site_post_refused(self):
        req = urllib.request.Request(self.base + "/api/endpoints/llm/start", data=b"", method="POST",
                                     headers={"Origin": "https://evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(caught.exception.code, 403)
        self.assertEqual(FakeVast.rented, [])

    def test_config_file_is_private(self):
        self.assertEqual(self.store.config_path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
