"""VastClient against a fake vast.ai server: paths, versions and bodies.

Requests match the official vastai CLI: env as a dict, CLI runtype strings,
v0 paths with a trailing slash, and the v1 instance list (paged).
"""
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import vast  # noqa: E402


class FakeApi(BaseHTTPRequestHandler):
    calls = []

    def log_message(self, *args):
        pass

    def reply(self, code, payload):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_any(self, method):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length)) if length else None
        url = urlsplit(self.path)
        FakeApi.calls.append((method, url.path, parse_qs(url.query), body, self.headers.get("Authorization")))
        if url.path == "/api/v0/instances/" and method == "GET":
            return self.reply(410, {"success": False, "error": "deprecated_endpoint"})
        if url.path == "/api/v1/instances":
            after = parse_qs(url.query).get("after_token", [None])[0]
            if after is None:
                return self.reply(200, {"success": True, "instances": [{"id": 1}], "next_token": "p2"})
            return self.reply(200, {"success": True, "instances": [{"id": 2}], "next_token": None})
        if url.path == "/api/v0/instances/5/" and method == "GET":
            return self.reply(200, {"instances": {"id": 5, "actual_status": "running"}})
        if url.path == "/api/v0/instances/6/" and method == "GET":
            return self.reply(404, {"success": False, "error": "not_found"})
        if url.path.startswith("/api/v0/instances/") and method in ("DELETE", "PUT"):
            return self.reply(200, {"success": True})
        if url.path == "/api/v0/bundles/" and method == "POST":
            return self.reply(200, {"offers": [{"id": 9, "dph_total": 0.2}]})
        if url.path == "/api/v0/asks/9/" and method == "PUT":
            return self.reply(200, {"success": True, "new_contract": 77})
        if url.path == "/api/v0/asks/10/" and method == "PUT":
            return self.reply(410, {"success": False, "error": "no_such_ask"})
        if url.path == "/api/v0/users/current":
            return self.reply(200, {"id": 31, "credit": 12.34, "balance": -3.5})
        if url.path == "/api/v0/template" and method == "GET":
            filters = json.loads(parse_qs(url.query)["select_filters"][0])
            mine = {"hash_id": "abc123", "name": "My LLM", "creator_id": 31, "private": True}
            if filters == {"creator_id": {"eq": 31}}:
                # the search can still mix in other creators' public templates
                return self.reply(200, {"templates": [mine, {"hash_id": "pub", "creator_id": 7}]})
            if filters == {"hash_id": {"eq": "abc123"}}:
                return self.reply(200, {"templates": [mine]})
            return self.reply(200, {"templates": []})
        self.reply(404, {"error": f"unexpected {method} {url.path}"})

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PUT(self):
        self.handle_any("PUT")

    def do_DELETE(self):
        self.handle_any("DELETE")


class VastApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeApi)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        FakeApi.calls = []
        self.client = vast.VastClient("key", base=f"http://127.0.0.1:{self.server.server_address[1]}/api")

    def test_default_base(self):
        self.assertEqual(vast.API, "https://console.vast.ai/api")

    def test_list_uses_v1_and_follows_pages(self):
        self.assertEqual([i["id"] for i in self.client.instances()], [1, 2])
        self.assertEqual([c[1] for c in FakeApi.calls], ["/api/v1/instances", "/api/v1/instances"])
        self.assertEqual(FakeApi.calls[1][2]["after_token"], ["p2"])
        self.assertEqual(FakeApi.calls[0][4], "Bearer key")

    def test_show_destroy_stop(self):
        self.assertEqual(self.client.instance(5)["actual_status"], "running")
        self.assertIsNone(self.client.instance(6))
        self.client.destroy(5)
        self.client.stop(5)
        self.assertEqual([(c[0], c[1]) for c in FakeApi.calls[2:]],
                         [("DELETE", "/api/v0/instances/5/"), ("PUT", "/api/v0/instances/5/")])
        self.assertEqual(FakeApi.calls[3][3], {"state": "stopped"})

    def test_search_body(self):
        offers = self.client.search_offers({"gpu_ram": {"gte": 8000}}, limit=3)
        self.assertEqual(offers, [{"id": 9, "dph_total": 0.2}])
        body = FakeApi.calls[0][3]
        self.assertEqual((body["type"], body["limit"], body["gpu_ram"]), ("on-demand", 3, {"gte": 8000}))

    def test_rent_sends_env_as_a_dict_like_the_cli(self):
        env = {"-p 8000:8000": "1", "OPEN_BUTTON_TOKEN": "tok", "PORTAL_CONFIG": "localhost:1111:11111:/:Portal|x"}
        self.assertEqual(self.client.rent(9, image="img:tag", env=env, disk=40,
                                          runtype="jupyter_direc ssh_direc ssh_proxy", label="vast-launcher:llm"), 77)
        body = FakeApi.calls[0][3]
        self.assertEqual(body["env"], env)  # values kept whole: no quoting to get wrong
        self.assertEqual((body["runtype"], body["disk"], body["label"]),
                         ("jupyter_direc ssh_direc ssh_proxy", 40, "vast-launcher:llm"))
        self.assertNotIn("client_id", body)

    def test_taken_offer_raises(self):
        with self.assertRaises(vast.VastError):
            self.client.rent(10, image="img", env={}, disk=10)

    def test_my_templates_are_filtered_to_this_account(self):
        found = self.client.my_templates()
        self.assertEqual([t["hash_id"] for t in found], ["abc123"])
        query = FakeApi.calls[1][2]
        self.assertEqual(json.loads(query["select_cols"][0]), ["*"])
        self.assertEqual(self.client.template("abc123")["name"], "My LLM")
        self.assertIsNone(self.client.template("gone"))

    def test_rent_from_vast_template_sends_hash_and_only_our_env(self):
        self.client.rent(9, env={"OPEN_BUTTON_TOKEN": "tok"}, disk=30, label="l", template_hash="abc123")
        body = FakeApi.calls[0][3]
        self.assertEqual(body, {"template_hash_id": "abc123", "env": {"OPEN_BUTTON_TOKEN": "tok"}, "disk": 30, "label": "l"})

    def test_balance(self):
        self.assertEqual(self.client.balance(), 12.34)  # credit, not the separate balance field

    def test_runtypes_match_the_cli(self):
        allowed = {"jupyter_direc ssh_direc ssh_proxy", "jupyter_proxy ssh_proxy", "ssh_direc ssh_proxy", "ssh_proxy", "args"}
        repo = Path(__file__).resolve().parent.parent.parent
        for file in repo.glob("template-*.json"):
            self.assertIn(vast.runtype_for(json.loads(file.read_text())), allowed, file.name)


if __name__ == "__main__":
    unittest.main()
