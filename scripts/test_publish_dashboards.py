"""The ci-dashboard publisher, against a made-up Grafana. Standard library only."""

from __future__ import annotations

import io
import json
import os
import sys
import threading
import unittest
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1] / "plugins/ci-dashboard/skills/ci-dashboard"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))

import publish_dashboards as pd  # noqa: E402

FILES = [str(SKILL / "assets" / name) for name in ("ci-pipeline.json", "ci-job-detail.json")]


class FakeGrafana(BaseHTTPRequestHandler):
    """Keeps pages by uid, and answers queries from the repositories that each data source holds."""

    pages: dict[str, dict]
    sources: dict[str, dict[str, list[str]] | None]
    writes: list[str]

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path)
        query = dict(urllib.parse.parse_qsl(path.query))
        if path.path == "/api/datasources":
            self.answer([{"uid": uid, "name": uid.upper(), "type": pd.SOURCE_TYPE} for uid in self.sources])
        elif path.path == "/api/search":
            self.answer([{"uid": uid, "title": page["title"]} for uid, page in self.pages.items()
                         if query.get("tag", "") in ["", *page.get("tags", [])]
                         and query.get("query", "").lower() in page["title"].lower()])
        elif (uid := path.path.removeprefix("/api/dashboards/uid/")) in self.pages:
            self.answer({"dashboard": self.pages[uid], "meta": {"folderUid": "team"}})
        else:
            self.answer({"message": "Dashboard not found"}, 404)

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/dashboards/db":
            page = body["dashboard"]
            if page["uid"] in self.pages and not body["overwrite"]:
                self.answer({"message": "version mismatch"}, 412)
                return
            self.pages[page["uid"]] = page
            self.writes.append(page["uid"])
            self.answer({"status": "success"})
            return
        query = body["queries"][0]
        held = self.sources[query["datasource"]["uid"]]
        if held is None:
            self.answer({"message": "relation \"ci_workflows\" does not exist"}, 400)
            return
        sql = query["rawSql"]
        if "DISTINCT repository" in sql:
            values = list(held)
        elif "DISTINCT name" in sql:
            values = next(names for repository, names in held.items() if f"'{repository}'" in sql)
        else:
            values = ["test"]
        self.answer({"results": {"A": {"frames": [{"data": {"values": [values]}}]}}})

    def answer(self, body: object, code: int = 200) -> None:
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *_: object) -> None:
        pass


class Publishing(unittest.TestCase):
    def setUp(self) -> None:
        FakeGrafana.pages, FakeGrafana.writes = {}, []
        FakeGrafana.sources = {"ci": {"octo/app": ["CI", "Lint"], "octo/web": ["Checks"]}}
        server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGrafana)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.url = f"http://127.0.0.1:{server.server_port}"

    def publish(self, *arguments: str) -> tuple[int, str]:
        said = io.StringIO()
        with (mock.patch.dict(os.environ, {"GRAFANA_TOKEN": "t"}), redirect_stdout(said), redirect_stderr(said),
              mock.patch.object(sys, "argv", ["publish_dashboards.py", "--grafana", self.url, *arguments])):
            code = pd.main()
        return code, said.getvalue()

    def first(self) -> None:
        code, said = self.publish("--repository", "octo/app", "--pr-workflow", "CI", *FILES)
        self.assertEqual((code, FakeGrafana.writes), (0, ["ci-pipeline", "ci-job-detail"]), said)
        FakeGrafana.writes.clear()

    def test_a_second_repository_joins_the_pages_that_are_there(self):
        self.first()
        FakeGrafana.pages["ci-pipeline"]["title"] = "Our CI pipeline"  # The team's own change.
        before = json.dumps(FakeGrafana.pages, sort_keys=True)
        code, said = self.publish("--repository", "octo/web", "--pr-workflow", "Checks", *FILES)
        self.assertEqual((code, FakeGrafana.writes), (0, []), said)
        self.assertEqual(json.dumps(FakeGrafana.pages, sort_keys=True), before)
        for line, uid in zip(said.splitlines(), ("ci-pipeline", "ci-job-detail"), strict=True):
            self.assertIn(f"already there, left as it is: {self.url}/d/{uid}?", line)
            chosen = urllib.parse.parse_qs(urllib.parse.urlsplit(line.split(": ", 1)[1]).query)
            self.assertEqual(chosen, {"var-datasource": ["ci"], "var-repository": ["octo/web"],
                                      "var-pr_workflow": ["Checks"], "var-workflow": ["Checks"], "var-family": ["test"]})

    def test_replace_publishes_over_them(self):
        self.first()
        code, said = self.publish("--repository", "octo/app", "--pr-workflow", "Lint", "--replace", *FILES)
        self.assertEqual((code, FakeGrafana.writes), (0, ["ci-pipeline", "ci-job-detail"]), said)
        self.assertEqual(pd.opens_with(FakeGrafana.pages["ci-pipeline"], "pr_workflow"), ["Lint"])

    def test_pages_at_other_addresses_are_not_built_twice(self):
        self.first()
        FakeGrafana.pages = {f"team-{uid}": page for uid, page in FakeGrafana.pages.items()}
        wanted = ("--repository", "octo/web", "--pr-workflow", "Checks", *FILES)
        code, said = self.publish(*wanted)
        self.assertEqual((code, FakeGrafana.writes), (1, []))
        self.assertIn("/d/team-ci-pipeline, /d/team-ci-job-detail", said)
        code, said = self.publish("--second-set", *wanted)
        self.assertEqual((code, len(FakeGrafana.pages)), (0, 4), said)

    def test_the_pages_say_which_database_they_read(self):
        self.first()
        FakeGrafana.sources["shop"] = None
        code, said = self.publish("--repository", "octo/web", "--pr-workflow", "Checks", *FILES)
        self.assertEqual(code, 0, said)
        self.assertIn("var-datasource=ci", said)

    def test_a_repository_the_collector_does_not_copy_yet(self):
        self.first()
        code, said = self.publish("--repository", "octo/new", "--pr-workflow", "CI", *FILES)
        self.assertEqual((code, FakeGrafana.writes), (1, []))
        self.assertIn("no octo/new yet; it has: octo/app, octo/web", said)

    def test_a_page_of_something_else_stays(self):
        FakeGrafana.pages["ci-pipeline"] = {"uid": "ci-pipeline", "title": "CI pipeline", "tags": ["ours"]}
        code, said = self.publish("--repository", "octo/app", "--pr-workflow", "CI", *FILES)
        self.assertEqual((code, FakeGrafana.writes), (1, []))
        self.assertIn("another page at /d/ci-pipeline", said)

    def test_find(self):
        self.assertEqual(self.publish("--find")[0], 0)
        self.first()
        FakeGrafana.sources["shop"] = None
        FakeGrafana.pages["old"] = {"uid": "old", "title": "GitHub Actions times"}
        FakeGrafana.pages["city"] = {"uid": "city", "title": "Cities"}
        code, said = self.publish("--find")
        self.assertEqual((code, FakeGrafana.writes), (0, []))
        self.assertEqual(said.splitlines(), [
            f"page: CI pipeline, {self.url}/d/ci-pipeline, opens on octo/app",
            f"page: CI job detail, {self.url}/d/ci-job-detail, opens on octo/app",
            f"page made by something else: GitHub Actions times, {self.url}/d/old",
            "data source: CI (ci) holds octo/app, octo/web",
            "data source: SHOP (shop) has no CI history that Grafana can read",
        ])

    def test_find_on_an_empty_grafana(self):
        FakeGrafana.sources = {}
        self.assertEqual(self.publish("--find"), (0, "no CI pages and no CI history here yet\n"))


if __name__ == "__main__":
    unittest.main()
