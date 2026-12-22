#!/usr/bin/env python3
"""Publish the two CI pages to a Grafana, set to one repository, through Grafana's HTTP API.

Part of the ci-dashboard Agent Skill (https://github.com/musher-dev/sdk-agent-skills, MIT). It needs Python 3.11 or
later and nothing outside the standard library. Run it again to publish a changed page: the pages keep their addresses.

    GRAFANA_TOKEN=... python3 publish_dashboards.py --grafana https://grafana.example.com \\
        --repository OWNER/NAME --pr-workflow "CI" [--pr-workflow "Lint"] ci-pipeline.json ci-job-detail.json

The token is a Grafana service account's, with the Editor role; or set GRAFANA_USER and GRAFANA_PASSWORD, for a Grafana
on this machine. It asks the data source for the repository first, so it stops before publishing when the data source,
the repository or a workflow is not there yet.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

SOURCE_TYPE = "grafana-postgresql-datasource"
TAG = "ci-dashboard"


class PublishError(Exception):
    """What stops the pages from being published."""


class NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect means a sign-in page or another address: say so, and send the token nowhere else."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201, PLR0913
        host = urllib.parse.urlsplit(newurl).netloc
        raise PublishError(f"{req.full_url} redirects to {host}: use Grafana's own address, and if a sign-in page stands "
                           "before it, let requests with a service account token through")


class Grafana:
    def __init__(self, url: str, authorization: str):
        self.url = url.rstrip("/")
        self._authorization = authorization
        self._open = urllib.request.build_opener(NoRedirects).open

    def call(self, method: str, path: str, body: Any = None) -> Any:
        request = urllib.request.Request(  # noqa: S310 - main() allows only http and https
            f"{self.url}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
            headers={"Accept": "application/json", "Authorization": self._authorization,
                     "Content-Type": "application/json", "User-Agent": "ci-dashboard-publisher"})
        try:
            with self._open(request, timeout=60) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                try:
                    message = json.loads(error.read()).get("message", "")
                except (ValueError, AttributeError):
                    message = ""
            if error.code == 404:
                return None
            hint = {401: " (the token is wrong or has expired)", 403: " (the service account needs the Editor role)"}
            said = f"{error.code} {message or error.reason}{hint.get(error.code, '')}"
            raise PublishError(f"{method} {path}: {said}") from None
        except (OSError, http.client.HTTPException) as error:
            raise PublishError(f"{method} {path}: no answer from {self.url} ({error})") from None
        except ValueError:
            raise PublishError(f"{method} {path}: the answer is not JSON; is {self.url} a Grafana?") from None

    def source(self, wanted: str | None) -> dict[str, Any]:
        """The PostgreSQL data source to read: the one asked for, by uid or name, or the only one there is."""
        sources = [item for item in self.call("GET", "/api/datasources") or [] if item.get("type") == SOURCE_TYPE]
        if wanted:
            sources = [item for item in sources if wanted in (item["uid"], item["name"])]
        if len(sources) == 1:
            return sources[0]
        names = ", ".join(f"{item['name']} ({item['uid']})" for item in sources)
        raise PublishError(f"choose a data source with --source: {names}" if sources else
                           f"Grafana has no PostgreSQL data source{f' called {wanted}' if wanted else ''}")

    def query(self, uid: str, sql: str) -> list[Any]:
        """The first column that a query answers."""
        answer = self.call("POST", "/api/ds/query", {
            "from": "now-90d", "to": "now",
            "queries": [{"refId": "A", "datasource": {"uid": uid, "type": SOURCE_TYPE}, "rawSql": sql, "format": "table"}],
        })
        result = ((answer or {}).get("results") or {}).get("A") or {}
        if result.get("error"):
            raise PublishError(f"the data source refused a query: {result['error']}")
        values = [frame.get("data", {}).get("values") or [] for frame in result.get("frames") or []]
        return values[0][0] if values and values[0] else []


def quoted(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def choose(page: dict[str, Any], choices: dict[str, Any]) -> None:
    """Set the values the page's variables open with."""
    for variable in page["templating"]["list"]:
        if variable["name"] in choices:
            value = choices[variable["name"]]
            text = value[0] if variable["name"] == "datasource" else value
            variable["current"] = {"text": text, "value": value[1] if variable["name"] == "datasource" else value}


def publish(grafana: Grafana, page: dict[str, Any], folder: str | None, *, replace: bool) -> str:
    there = grafana.call("GET", f"/api/dashboards/uid/{page['uid']}")
    if there and TAG not in (there["dashboard"].get("tags") or []) and not replace:
        raise PublishError(f"Grafana has another page at /d/{page['uid']}, called {there['dashboard'].get('title')}; "
                           "change uid and the links in both files, or pass --replace")
    folder_uid = there["meta"].get("folderUid") if there else None
    if folder:
        folders = grafana.call("GET", "/api/folders?limit=1000") or []
        folder_uid = next((item["uid"] for item in folders if item["title"] == folder), None)
        if folder_uid is None:
            folder_uid = grafana.call("POST", "/api/folders", {"title": folder})["uid"]
    answer = grafana.call("POST", "/api/dashboards/db", {
        "dashboard": page | {"id": None}, "folderUid": folder_uid or "", "overwrite": True,
        "message": "Published by publish_dashboards.py"})
    if not answer:
        raise PublishError("Grafana did not take the page: no such folder")
    # The address people use, whatever root_url Grafana is set to.
    return f"{grafana.url}/d/{page['uid']}"


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("pages", nargs="+", type=Path, help="ci-pipeline.json and ci-job-detail.json")
    parser.add_argument("--grafana", required=True, metavar="URL")
    parser.add_argument("--repository", required=True, metavar="OWNER/NAME", help="the one the pages open with")
    parser.add_argument("--pr-workflow", action="append", required=True, metavar="NAME",
                        help="a workflow that a pull request waits for, by its name on GitHub; repeat it for each. The "
                             "first is the one the closed rows describe")
    parser.add_argument("--source", metavar="UID", help="the PostgreSQL data source; needed only when there are several")
    parser.add_argument("--folder", metavar="TITLE", help="the folder to put the pages in, made if it is not there")
    parser.add_argument("--replace", action="store_true", help="replace a page of the same uid that this did not make")
    options = parser.parse_args()
    token, user = os.environ.get("GRAFANA_TOKEN"), os.environ.get("GRAFANA_USER")
    if token:
        authorization = f"Bearer {token}"
    elif user and os.environ.get("GRAFANA_PASSWORD"):
        login = f"{user}:{os.environ['GRAFANA_PASSWORD']}"
        authorization = "Basic " + base64.b64encode(login.encode()).decode()
    else:
        parser.error("set GRAFANA_TOKEN, or GRAFANA_USER and GRAFANA_PASSWORD")
    address = urllib.parse.urlsplit(options.grafana)
    if address.scheme != "https" and address.hostname not in ("localhost", "127.0.0.1", "::1"):
        parser.error("--grafana must start with https://, unless it is this machine")
    grafana = Grafana(options.grafana, authorization)
    try:
        source = grafana.source(options.source)
        repositories = grafana.query(source["uid"], "SELECT DISTINCT repository FROM ci_workflows ORDER BY 1")
        if options.repository not in repositories:
            raise PublishError(f"the database has no {options.repository} yet; it has: {', '.join(repositories) or 'none'}")
        workflows = grafana.query(source["uid"], "SELECT DISTINCT name FROM ci_workflows WHERE repository = "
                                  f"{quoted(options.repository)} ORDER BY 1")
        unknown = [name for name in options.pr_workflow if name not in workflows]
        if unknown:
            raise PublishError(f"{options.repository} has no workflow called {', '.join(unknown)}; "
                               f"it has: {', '.join(workflows)}")
        slowest = grafana.query(source["uid"], f"""
            SELECT j.family FROM ci_job_facts AS j
            WHERE j.repository = {quoted(options.repository)} AND j.workflow = {quoted(options.pr_workflow[0])}
              AND j.stage = 'pr' AND j.ran AND NOT j.is_gate AND j.run_created_at > now() - interval '45 days'
            GROUP BY j.family ORDER BY sum(j.runner_seconds) DESC NULLS LAST LIMIT 1""")
        choices = {
            "datasource": (source["name"], source["uid"]),
            "repository": options.repository,
            "pr_workflow": options.pr_workflow,
            "workflow": options.pr_workflow[0],
            "family": slowest[0] if slowest else "",
        }
        for path in options.pages:
            page = json.loads(path.read_text(encoding="utf-8"))
            choose(page, choices)
            print(publish(grafana, page, options.folder, replace=options.replace))
    except (PublishError, OSError, ValueError, KeyError) as error:
        print(f"publish_dashboards.py: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
