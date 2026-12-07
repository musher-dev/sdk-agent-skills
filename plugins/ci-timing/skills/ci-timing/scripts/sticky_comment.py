#!/usr/bin/env python3
"""Post the CI timing report as one pull request comment, and update that comment on every later run.

Part of the ci-timing Agent Skill (https://github.com/musher-dev/sdk-agent-skills,
MIT). Copy it beside ci_timing.py.

It reads comment.md, which ci_timing.py wrote, puts the page's address in place
of ``__CI_TIMING_PAGE_URL__``, then looks through the pull request's comments
for one that opens with ``<!-- ci-timing-report -->``. It edits that comment
(PATCH /repos/{owner}/{repo}/issues/comments/{id}) or, when there is none,
creates one (POST /repos/{owner}/{repo}/issues/{number}/comments). A pull
request is an issue to these endpoints. Both need the token's
``pull-requests: write``.

The token in a pull request from a fork, or one Dependabot opened, is
read-only by default, so the write is refused. That is not the report's
failure: this prints a notice and exits 0, and the job summary still carries
the report. Any other refusal exits 1.

Python 3.11 or later, standard library only. It sends nothing anywhere but
GitHub's REST API (GITHUB_API_URL, else https://api.github.com), with the token
in GH_TOKEN or GITHUB_TOKEN.

Usage:
    python3 sticky_comment.py --repo OWNER/NAME --pr N --body comment.md [--page-url URL]
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import sys
import urllib.parse
from http import HTTPStatus
from pathlib import Path
from typing import Final

MARKER: Final = "<!-- ci-timing-report -->"
PAGE_URL_PLACEHOLDER: Final = "__CI_TIMING_PAGE_URL__"
PER_PAGE: Final = 100
MAX_PAGES: Final = 30
TIMEOUT_SECONDS: Final = 30


class Refused(Exception):
    def __init__(self, status: int, reason: str) -> None:
        super().__init__(f"{status} {reason}")
        self.status = status


def call(api: str, token: str, method: str, path: str, body: dict[str, str] | None = None) -> object:
    parsed = urllib.parse.urlsplit(api)
    if parsed.scheme != "https" or not parsed.hostname:
        raise SystemExit(f"sticky-comment: {api!r} is not an https:// API address")
    connection = http.client.HTTPSConnection(parsed.hostname, parsed.port, timeout=TIMEOUT_SECONDS)
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "ci-timing-report",
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    try:
        connection.request(method, parsed.path.rstrip("/") + path, body=data, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        if response.status not in (HTTPStatus.OK, HTTPStatus.CREATED):
            raise Refused(response.status, response.reason or "HTTP error")
        return json.loads(raw.decode("utf-8")) if raw else None
    finally:
        connection.close()


def existing_comment(api: str, token: str, repo: str, pr: int) -> int | None:
    """The id of the pull request's report comment, if it has one."""
    for page in range(1, MAX_PAGES + 1):
        batch = call(api, token, "GET", f"/repos/{repo}/issues/{pr}/comments?per_page={PER_PAGE}&page={page}")
        if not isinstance(batch, list):
            return None
        for comment in batch:
            if isinstance(comment, dict) and str(comment.get("body") or "").startswith(MARKER):
                return int(comment["id"])
        if len(batch) < PER_PAGE:
            return None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--pr", type=int, required=True, help="the pull request's number")
    parser.add_argument("--body", type=Path, required=True, help="comment.md, as ci_timing.py wrote it")
    parser.add_argument("--page-url", default="", help="the uploaded page's address (the artifact-url output)")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        parser.error(f"--repo {args.repo!r} is not owner/name")
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        print("sticky-comment: set GH_TOKEN or GITHUB_TOKEN", file=sys.stderr)
        return 2
    api = os.environ.get("GITHUB_API_URL") or "https://api.github.com"

    text = args.body.read_text(encoding="utf-8")
    if not text.startswith(MARKER):
        print(f"sticky-comment: {args.body} does not open with {MARKER}", file=sys.stderr)
        return 2
    if args.page_url:
        text = text.replace(PAGE_URL_PLACEHOLDER, args.page_url)
    else:
        text = text.replace(f"[Where the time went]({PAGE_URL_PLACEHOLDER})", "The page was not uploaded.")

    try:
        found = existing_comment(api, token, args.repo, args.pr)
        if found is None:
            call(api, token, "POST", f"/repos/{args.repo}/issues/{args.pr}/comments", {"body": text})
            print(f"sticky-comment: commented on #{args.pr}")
        else:
            call(api, token, "PATCH", f"/repos/{args.repo}/issues/comments/{found}", {"body": text})
            print(f"sticky-comment: updated comment {found} on #{args.pr}")
    except Refused as error:
        if error.status in (HTTPStatus.FORBIDDEN, HTTPStatus.NOT_FOUND):
            # A fork's or Dependabot's pull request: the token is read-only. The job summary has the report.
            print(f"::notice title=CI timing::GitHub refused the comment ({error}); the report is in the job summary")
            return 0
        print(f"sticky-comment: GitHub refused the comment: {error}", file=sys.stderr)
        return 1
    except (http.client.HTTPException, TimeoutError, OSError, ValueError) as error:
        print(f"sticky-comment: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
