import http.client
import json
import tempfile
from pathlib import Path
import threading
import unittest

from app import make_server


class AppTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.server = make_server(self.temp.name, port=0, demo=True)
        self.port = self.server.server_address[1]
        self.origin = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 3)
        self.addCleanup(self.server.shutdown)

    def request(self, path, payload=None, more=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            headers = dict(more or {})
            if payload is not None:
                headers.setdefault("Content-Type", "application/json")
                headers.setdefault("Origin", self.origin)
                headers.setdefault("X-ActionHub-CSRF", self.server.board.csrf)
            conn.request("GET" if payload is None else "POST", path,
                         None if payload is None else json.dumps(payload), headers)
            response = conn.getresponse()
            data = response.read()
            return response.status, json.loads(data) if "application/json" in response.getheader("Content-Type","") else data
        finally:
            conn.close()

    def test_demo_and_static(self):
        self.assertEqual(self.request("/")[0], 200)
        for path in ("/../app.py", "/data/plans/release-demo.md", "/.git/config"):
            self.assertEqual(self.request(path)[0], 404)
        s = self.request("/api/state")[1]
        self.assertEqual(s["forecast"]["covered"], 2)
        self.assertNotIn(self.temp.name, json.dumps(s))
        self.assertTrue(any(t["scheduled_date"] == s["today"] for p in s["plans"] for t in p["tasks"]))

    def test_create_schedule_toggle_and_stale(self):
        self.assertEqual(self.request("/api/projects", {"id": "sample", "markdown": "# Test\n- [ ] A task\n"})[0],200)
        task = next(p for p in self.request("/api/state")[1]["plans"] if p["id"] == "sample")["tasks"][0]
        data = {"id":"sample","line":task["line"],"expected":task["source_line"],"operation":"schedule","date":"2027-02-01"}
        self.assertEqual(self.request("/api/tasks",data)[0],200)
        self.assertEqual(self.request("/api/tasks",data)[0],400)
        file = Path(self.temp.name) / "sample.md"
        self.assertIn("@2027-02-01",file.read_text())
        data.update(operation="toggle", done=True, expected=file.read_text().splitlines()[1])
        self.assertEqual(self.request("/api/tasks",data)[0],200)
        self.assertIn("- [x]",file.read_text())

    def test_reject_invalid_writes(self):
        payload={"id":"sample","markdown":"# Test"}
        self.assertEqual(self.request("/api/projects",payload,{"Origin":"https://example.com"})[0],403)
        self.assertEqual(self.request("/api/projects",payload,{"X-ActionHub-CSRF":"bad"})[0],403)
        self.assertEqual(self.request("/api/state",more={"Host":"example.com"})[0],403)
        self.assertEqual(self.request("/api/projects",{"id":"../sample","markdown":"# Test"})[0],400)
        file=Path(self.temp.name)/"linked.md"
        file.symlink_to(Path(self.temp.name)/"release-demo.md")
        self.assertEqual(self.request("/api/projects",{"id":"linked","markdown":"# Test"})[0],400)
        self.assertNotIn("linked", [p["id"] for p in self.request("/api/state")[1]["plans"]])
