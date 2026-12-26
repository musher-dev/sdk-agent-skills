"""The ci-dashboard collector, on made-up GitHub answers, and its log reader (test_test_logs.py) on its samples.

`task test:ci-dashboard` runs it with a PostgreSQL of its own; without CI_DASHBOARD_TEST_DATABASE_URL, an owner's
address to an empty server, the database tests are skipped.
"""

from __future__ import annotations

import email.message
import io
import json
import os
import re
import sys
import threading
import unittest
import urllib.error
import urllib.parse
from contextlib import redirect_stdout
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1] / "plugins/ci-dashboard/skills/ci-dashboard"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SKILL / "scripts"))

import ci_collector as cc  # noqa: E402
import test_test_logs  # noqa: E402

REPO = "octo/app"
START = datetime(2026, 3, 2, 12, 0, tzinfo=UTC)
NOW = START + timedelta(days=1, hours=1)
RULES = cc.Rules()
DATABASE = os.environ.get("CI_DASHBOARD_TEST_DATABASE_URL")


def at(seconds: float) -> str:
    return cc.format_time(START + timedelta(seconds=seconds))


def run(number: int = 1, *, start: float = 0, end: float = 600, **changes) -> dict:
    return {
        "id": 1000 + number, "workflow_id": 7, "name": "CI", "run_number": number, "run_attempt": 1,
        "event": "pull_request", "head_branch": "feature", "head_sha": f"sha{number}", "display_title": "feat: a thing",
        "head_commit": {"message": "wip\n\nmore"}, "head_repository": {"full_name": REPO}, "pull_requests": [],
        "actor": {"login": "ada"}, "status": "completed", "conclusion": "success", "created_at": at(start),
        "run_started_at": at(start), "updated_at": at(end), "html_url": f"https://github.com/{REPO}/actions/runs/{number}",
    } | changes


def job(number: int, name: str, start: float, end: float, conclusion: str = "success", *, run_id: int = 1001,
        attempt: int = 1, created: float | None = None, steps: list | None = None, ran: bool = True) -> dict:
    if steps is None:
        steps = [{"number": 1, "name": f"Run {name}", "status": "completed", "conclusion": conclusion,
                  "started_at": at(start), "completed_at": at(end)}] if ran else []
    return {
        "id": number, "run_id": run_id, "run_attempt": attempt, "name": name, "status": "completed",
        "conclusion": conclusion, "created_at": at(start if created is None else created), "started_at": at(start),
        "completed_at": at(end), "runner_name": "GitHub Actions 1" if ran else "", "labels": ["ubuntu-latest"],
        "steps": steps, "html_url": f"https://github.com/{REPO}/actions/runs/1/job/{number}",
    }


def step(number: int, conclusion: str) -> dict:
    return {"number": number, "name": f"step {number}", "status": "completed", "conclusion": conclusion,
            "started_at": at(0), "completed_at": at(1)}


def history(the_run: dict, *jobs: dict, now: datetime = NOW) -> cc.History:
    return cc.history_of(cc.run_from_api(REPO, the_run, "main", RULES), [cc.job_from_api(j, RULES) for j in jobs], now)


class Names(unittest.TestCase):
    def test_shards(self):
        for name, wanted in {
            "test 2 of 4": ("test", 2, 4),
            "API / test (2 of 4)": ("API / test", 2, 4),
            "test (2, 4)": ("test", 2, 4),
            "test (2/4)": ("test", 2, 4),
            "test 2/4": ("test", 2, 4),
            "test (0, 4)": ("test", 0, 4),
            "test (ubuntu-latest) 2 of 4": ("test (ubuntu-latest)", 2, 4),
            "test ${{ matrix.shard }} of ${{ matrix.total }}": ("test", None, None),
            "test ${{ matrix.shard }} of ${{ matr": ("test", None, None),
            # Not shards: a version, two versions, a platform, a number above its total.
            "test (3.12)": ("test (3.12)", None, None),
            "test (22)": ("test (22)", None, None),
            "test (20, 3)": ("test (20, 3)", None, None),
            "test (3.12, ubuntu-latest)": ("test (3.12, ubuntu-latest)", None, None),
            "build on ${{ matrix.os }} / ${{ matrix.python }}": ("build on * / *", None, None),
        }.items():
            with self.subTest(name):
                self.assertEqual(cc.family_of(name, RULES), wanted)

    def test_a_pattern_of_ones_own(self):
        rules = cc.Rules(shard=re.compile(r"^(?P<family>.+) #(?P<shard>\d+)$"))
        self.assertEqual(cc.family_of("e2e #3", rules), ("e2e", 3, None))
        self.assertEqual(cc.family_of("e2e 3 of 4", rules), ("e2e 3 of 4", None, None))

    def test_stages(self):
        for wanted, (event, branch, own, title) in {
            "pr": ("pull_request", "feature", True, "x"),
            "release_pr": ("pull_request", "release-please--branches--main", True, "x"),
            "main": ("push", "main", True, "fix: x (#3)"),
            "release": ("push", "main", True, "chore(main): release 1.2.3"),
            "merge_queue": ("merge_group", "gh-readonly-queue/main/pr-3", True, "x"),
            "background": ("schedule", "main", True, "x"),
        }.items():
            with self.subTest(wanted):
                self.assertEqual(cc.stage_of(event, branch, own, title, "main", RULES), wanted)
        # A fork's branch may be called anything.
        self.assertEqual(cc.stage_of("pull_request", "changeset-release/main", False, None, "main", RULES), "pr")
        self.assertEqual(cc.stage_of("workflow_run", "main", False, None, "main", RULES), "background")
        self.assertEqual(cc.stage_of("push", "trunk", True, None, "trunk", RULES), "main")
        self.assertEqual(cc.stage_of("push", "v1.2.3", True, None, "main", RULES), "release")

    def test_pull_request_numbers(self):
        def number(**changes):
            return cc.run_from_api(REPO, run(**changes), "main", RULES).pr_number

        push = {"event": "push", "head_branch": "main"}
        self.assertEqual(number(**push, head_commit={"message": "fix: x (#12)\n\nbody (#9)"}), 12)
        self.assertEqual(number(**push, head_commit={"message": "Merge pull request #13 from a/b"}), 13)
        self.assertIsNone(number(**push, head_commit={"message": "fixes #12"}))
        here = {"number": 5, "base": {"repo": {"url": f"https://api.github.com/repos/{REPO}"}}}
        fork = {"number": 6, "base": {"repo": {"url": "https://api.github.com/repos/fork/app"}}}
        self.assertEqual(number(pull_requests=[fork, here]), 5)
        self.assertIsNone(number(pull_requests=[fork]))


class Outcomes(unittest.TestCase):
    def test_a_cancelled_job_that_failed_first_failed(self):
        def outcome(*conclusions):
            steps = [step(n, c) for n, c in enumerate(conclusions, 1)]
            return cc.job_from_api(job(1, "test", 0, 9, "cancelled", steps=steps), RULES).outcome

        self.assertEqual(outcome("success", "failure", "cancelled"), "failed")
        self.assertEqual(outcome("success", "cancelled", "failure"), "cancelled")

    def test_a_simple_run(self):
        made = history(run(), job(1, "lint", 10, 40), job(2, "test 1 of 2", 10, 300), job(3, "test 2 of 2", 12, 500),
                       job(4, "all green", 510, 515), job(5, "deploy", 0, 0, "skipped", ran=False))
        attempt = made.attempts[0]
        self.assertEqual((made.outcome, attempt.outcome, attempt.wall_seconds), ("passed", "passed", 600))
        self.assertEqual((attempt.jobs, attempt.executed_jobs, attempt.machine_seconds), (5, 4, 30 + 290 + 488 + 5))
        self.assertEqual((attempt.queue_seconds, attempt.finisher_job_id), (10, 3))
        self.assertEqual([j.job_id for j in made.jobs if j.is_gate], [4])
        self.assertEqual((made.jobs[2].start_offset_seconds, made.jobs[2].end_offset_seconds), (12, 500))

    def test_gates(self):
        def gates(*jobs):
            return [j.name for j in history(run(), *jobs).jobs if j.is_gate]

        # Gates can wait for gates, and a long job after the gate does not hide it.
        self.assertEqual(gates(job(1, "a", 0, 50), job(2, "b", 0, 60), job(3, "gate", 61, 63), job(4, "report", 64, 70)),
                         ["gate", "report"])
        self.assertEqual(gates(job(1, "a", 0, 50), job(2, "b", 0, 60), job(3, "gate", 61, 63), job(4, "report", 64, 300)),
                         ["gate"])
        # Too long, too few to wait for, or started too early.
        self.assertEqual(gates(job(1, "a", 0, 50), job(2, "b", 0, 60), job(3, "deploy", 61, 200)), [])
        self.assertEqual(gates(job(1, "a", 0, 50), job(2, "publish", 61, 70)), [])
        self.assertEqual(gates(job(1, "a", 0, 50), job(2, "b", 0, 60), job(3, "c", 55, 70)), [])

    def test_a_gate_that_failed_because_a_job_was_cancelled(self):
        made = history(run(conclusion="failure"), job(1, "scope", 0, 5), job(2, "test", 5, 30, "cancelled"),
                       job(3, "all green", 31, 33, "failure"))
        self.assertEqual((made.outcome, made.attempts[0].echo_failure), ("failed", True))
        made = history(run(conclusion="failure"), job(1, "scope", 0, 5), job(2, "test", 5, 30, "failure"),
                       job(3, "all green", 31, 33, "failure"))
        self.assertEqual((made.outcome, made.attempts[0].echo_failure), ("failed", False))

    def test_a_re_run_does_not_count_twice(self):
        the_run = run(run_attempt=2, run_started_at=at(1000), updated_at=at(1100))
        made = history(the_run, job(1, "lint", 5, 25), job(2, "test", 5, 305, "failure"),
                       job(3, "lint", 5, 25, attempt=2, created=1000), job(4, "test", 1010, 1100, attempt=2))
        first, second = made.attempts
        self.assertEqual((first.outcome, first.machine_seconds), ("failed", 320))
        self.assertEqual((second.outcome, second.machine_seconds, second.wall_seconds), ("passed", 90, 100))
        self.assertEqual([j.job_id for j in made.jobs if j.carried], [3])
        self.assertIsNone(made.jobs[2].runner_seconds)

    def test_unfinished_runs(self):
        running = run(status="in_progress", conclusion=None)
        done = job(1, "test", 0, 60)
        self.assertEqual(history(running, done, now=START + timedelta(hours=1)).outcome, None)
        self.assertEqual((history(running, done).outcome, history(running, done).github_status_stale), ("passed", True))
        self.assertEqual(history(running, done | {"status": "in_progress", "conclusion": None}).outcome, "stuck")

    def test_a_job_allowed_to_fail_does_not_fail_the_run(self):
        made = history(run(), job(1, "test", 0, 60), job(2, "nightly", 0, 60, "failure"))
        self.assertEqual((made.outcome, made.attempts[0].outcome), ("passed", "passed"))

    def test_shapes_github_never_promised(self):
        for item in (None, [], {}, run() | {"id": "1"}, run() | {"created_at": None}):
            with self.assertRaises(cc.ShapeError):
                cc.run_from_api(REPO, item, "main", RULES)
        with self.assertRaises(cc.ShapeError):
            history(run(), job(1, "test", 0, 1, run_id=5))


class SettingsAndLog(unittest.TestCase):
    GOOD = {"CI_REPOSITORIES": "octo/app, octo/web", "GITHUB_TOKEN": "gh-secret",
            "DATABASE_URL": "postgresql://ci:p%40ss@db/ci"}

    def test_good_ones(self):
        settings = cc.Settings.from_environment(self.GOOD | {"CI_SINCE": "2026-02-01", "CI_READER_ROLE": ""})
        self.assertEqual(settings.repositories, ("octo/app", "octo/web"))
        self.assertEqual((settings.first_day(NOW), settings.interval, settings.reader_role), (date(2026, 2, 1), 300, None))
        self.assertEqual(cc.Settings.from_environment(self.GOOD).first_day(NOW), date(2026, 2, 1))

    def test_bad_ones(self):
        for changes, said in (
            ({"CI_REPOSITORIES": ""}, "CI_REPOSITORIES"), ({"CI_REPOSITORIES": "app"}, "OWNER/NAME"),
            ({"CI_REPOSITORIES": "octo/app/../x"}, "OWNER/NAME"), ({"GITHUB_TOKEN": " "}, "GITHUB_TOKEN is not set"),
            ({"GITHUB_TOKEN_FILE": "/nowhere"}, "cannot be read"), ({"CI_SINCE": "yesterday"}, "CI_SINCE"),
            ({"CI_INTERVAL_SECONDS": "5"}, "60 or more"), ({"GITHUB_API_URL": "http://ghe.example.com"}, "https://"),
            ({"CI_SHARD_PATTERN": "(x"}, "regular expression"), ({"CI_SHARD_PATTERN": "x"}, "named groups"),
        ):
            with self.subTest(changes), self.assertRaisesRegex(cc.SettingsError, re.escape(said)):
                cc.Settings.from_environment(self.GOOD | changes)

    def test_secrets_stay_out_of_the_log(self):
        settings = cc.Settings.from_environment(self.GOOD)
        log = cc.Log()
        log.hide(settings)
        said = io.StringIO()
        with redirect_stdout(said):
            log(f"gh-secret p@ss p%40ss {settings.database_url}")
        self.assertRegex(said.getvalue(), r"Z \*\*\* \*\*\* \*\*\* \*\*\*\n$")
        self.assertNotIn("secret", repr(settings))
        self.assertNotIn("ss@", repr(settings))


class Answer(io.BytesIO):
    def __init__(self, body: object, headers: dict | None = None):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.headers = email.message.Message()
        for name, value in (headers or {}).items():
            self.headers[name] = value


VITEST = " Test Files  1 passed (1)\n      Tests  {} passed | 1 skipped (9)\n   Duration  4.21s\n"
STORAGE = "https://logs.example.com/"


def refusal(code: int, message: str, headers: dict | None = None):
    def opener(request, timeout):
        answer = Answer({"message": message}, headers)
        raise urllib.error.HTTPError(request.full_url, code, "no", answer.headers, answer)
    return opener


class GitHubClient(unittest.TestCase):
    def ask(self, opener) -> cc.GitHub:
        github = cc.GitHub("gh-secret", opener=opener, clock=lambda: 1_000.0)
        github.default_branch(REPO)
        return github

    def test_refusals(self):
        with self.assertRaises(cc.Refused):
            self.ask(refusal(403, "Resource not accessible by personal access token", {"X-RateLimit-Remaining": "9"}))
        with self.assertRaises(cc.Refused):
            self.ask(refusal(401, "Bad credentials"))
        with self.assertRaises(cc.Missing):
            self.ask(refusal(404, "Not Found"))
        with self.assertRaises(cc.GitHubError):
            self.ask(refusal(502, "Bad gateway"))

    def test_waits_as_long_as_github_asks(self):
        for headers, wait in (({"Retry-After": "120"}, 120), ({"Retry-After": "1"}, 60), ({}, 60),
                              ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "1900"}, 905),
                              ({"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": "99999"}, 3600)):
            with self.subTest(headers), self.assertRaises(cc.RateLimited) as caught:
                self.ask(refusal(403, "You have exceeded a secondary rate limit", headers))
            self.assertEqual(caught.exception.wait, wait)

    def test_a_renamed_repository_is_named(self):
        with self.assertRaisesRegex(cc.CollectorError, "called octo/new now"):
            self.ask(lambda request, timeout: Answer({"default_branch": "main", "full_name": "octo/new"}))

    def test_the_token_never_follows_a_redirect_to_another_host(self):
        request = cc.urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer gh-secret"})
        handler = cc._SameHostRedirects()
        kept = handler.redirect_request(request, None, 301, "moved", {}, "https://api.github.com/y")
        self.assertEqual(kept.get_header("Authorization"), "Bearer gh-secret")
        with self.assertRaises(urllib.error.HTTPError):
            handler.redirect_request(request, None, 301, "moved", {}, "https://elsewhere.example.com/y")


    def test_a_log_is_read_from_its_storage_without_the_token(self):
        asked = []

        def opener(request, timeout):
            asked.append((request.host, request.get_header("Authorization")))
            if request.host == "api.github.com":
                return refusal(302, "", {"Location": STORAGE + "7?sig=signed", "X-RateLimit-Remaining": "41"})(
                    request, timeout)
            return Answer(b"a line\n" * 1_000_000 + b"the end")

        github = cc.GitHub("gh-secret", opener=opener)
        tail = github.log_tail(REPO, 7)
        self.assertEqual(tail[-7:], b"the end")
        self.assertLess(len(tail), 3 * 1024 * 1024)
        self.assertEqual(asked, [("api.github.com", "Bearer gh-secret"), ("logs.example.com", None)])
        self.assertEqual((github.calls, github.remaining), (1, 41))

    def test_a_log_that_cannot_be_read(self):
        def storage(code: int):
            def opener(request, timeout):
                if request.host == "api.github.com":
                    return refusal(302, "", {"Location": STORAGE + "7?sig=signed"})(request, timeout)
                return refusal(code, "no")(request, timeout)
            return opener

        for opener, error in ((refusal(410, "Gone"), cc.Missing), (refusal(403, "Must have admin rights"), cc.Refused),
                              (storage(404), cc.Missing), (storage(500), cc.GitHubError),
                              (refusal(302, "", {"Location": "http://logs.example.com/7"}), cc.GitHubError)):
            with self.subTest(error), self.assertRaises(error) as caught:
                cc.GitHub("gh-secret", opener=opener).log_tail(REPO, 7)
            self.assertNotIn("signed", str(caught.exception))


class FakeGitHub(cc.GitHub):
    """Answers the collector's calls from two lists: runs with their jobs, and pull requests; and from the logs of some
    jobs, by the job's number. The repositories in `others` have runs of their own."""

    def __init__(self, runs: dict[int, tuple[dict, list[dict]]], pulls: list[dict], logs: dict[int, str] | None = None):
        super().__init__("gh-secret", opener=self.answer)
        self.runs_held, self.pulled, self.asked = runs, pulls, []
        self.logs_held = logs or {}
        self.others: dict[str, dict[int, tuple[dict, list[dict]]]] = {}
        self.broken: set[int] = set()
        self.logs_read: list[int] = []
        self.logs_refused = False

    @property
    def held(self) -> dict[int, tuple[dict, list[dict]]]:
        return self.runs_held

    def answer(self, request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        if request.full_url.startswith(STORAGE):
            return Answer(self.logs_held[int(url.path[1:])].encode())
        query = dict(urllib.parse.parse_qsl(url.query))
        self.asked.append(url.path)
        repository, path = "/".join(url.path.split("/")[2:4]), "".join(f"/{part}" for part in url.path.split("/")[4:])
        held = self.others.get(repository, self.held)
        page, size = int(query.get("page", 1)), int(query.get("per_page", 30))

        def cut(items):
            return items[(page - 1) * size:page * size]

        if path == "":
            return Answer({"default_branch": "main", "full_name": repository})
        if path == "/actions/workflows":
            return Answer({"total_count": 2, "workflows": [
                {"id": 7, "name": "CI", "path": ".github/workflows/ci.yml", "state": "active"},
                {"id": 8, "name": "Lint", "path": ".github/workflows/lint.yml", "state": "active"}]})
        if path == "/pulls":
            return Answer(cut(sorted(self.pulled, key=lambda p: p["updated_at"], reverse=True)))
        if path == "/actions/runs":
            runs = sorted((r for r, _ in held.values()), key=lambda r: r["created_at"], reverse=True)
            if "created" in query:
                runs = [r for r in runs if r["created_at"].startswith(query["created"])]
            return Answer({"total_count": len(runs), "workflow_runs": cut(runs)})
        number = int(path.split("/")[3])
        if number in self.broken:
            return refusal(502, "Bad gateway")(request, timeout)
        if path.endswith("/logs"):
            if self.logs_refused:
                return refusal(403, "Must have admin rights to Repository.")(request, timeout)
            if number not in self.logs_held:
                return refusal(410, "Gone")(request, timeout)
            self.logs_read.append(number)
            return refusal(302, "", {"Location": f"{STORAGE}{number}"})(request, timeout)
        if number not in held:
            return refusal(404, "Not Found")(request, timeout)
        jobs = held[number][1]
        return Answer({"total_count": len(jobs), "jobs": cut(jobs)})


def pull(number: int, title: str, branch: str, *, merged: float | None = None, repo: str = REPO, opened: float = -100,
         sha: str | None = None) -> dict:
    return {
        "number": number, "title": title, "user": {"login": "ada", "type": "User"}, "draft": False,
        "head": {"ref": branch, "repo": {"full_name": repo}}, "base": {"ref": "main"}, "created_at": at(opened),
        "updated_at": at(merged or 0), "closed_at": at(merged) if merged else None,
        "merged_at": at(merged) if merged else None, "merge_commit_sha": sha, "html_url": f"https://github.com/{REPO}/pull/{number}",
    }


@unittest.skipUnless(DATABASE, "CI_DASHBOARD_TEST_DATABASE_URL is not set")
class Collecting(unittest.TestCase):
    def setUp(self):
        import psycopg

        self.connection = psycopg.connect(DATABASE, autocommit=True)
        self.addCleanup(self.connection.close)
        self.connection.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
        self.connection.execute("DO $$ BEGIN CREATE ROLE ci_test_reader; EXCEPTION WHEN duplicate_object THEN NULL; END $$")
        self.store = cc.Store(self.connection)
        self.schema = cc.SCHEMA.read_text(encoding="utf-8")
        self.store.apply_schema(self.schema, "ci_test_reader")
        self.settings = cc.Settings((REPO,), "gh-secret", DATABASE, since=date(2026, 3, 1), rate_floor=0)

    def collect(self, github: FakeGitHub, now: datetime = NOW, **changes) -> cc.Report:
        (only,) = self.passes(github, now, **changes)
        if only.failure:
            raise only.failure
        return only.report

    def passes(self, github: FakeGitHub, now: datetime = NOW, **changes) -> list[cc.Pass]:
        settings = cc.replace(self.settings, **changes)
        with redirect_stdout(io.StringIO()):
            return cc.Collector(settings, github, self.store, threading.Event(),
                                clock=lambda: now).collect(settings.repositories)

    def rows(self, query: str, *parameters) -> list[tuple]:
        return self.connection.execute(query, parameters).fetchall()

    def daily(self, days: int, logs: dict[int, str], *jobs: tuple[str, int], **changes) -> FakeGitHub:
        """A run on main on each of the last so many days, each with the jobs named: job 1 of day 3 is number 31."""
        runs = []
        for day in range(1, days + 1):
            start = -(day - 1) * 86_400
            runs.append((run(day, start=start, end=start + 600, event="push", head_branch="main", **changes),
                         [job(day * 10 + number, name, start, start + 60) for name, number in jobs]))
        return FakeGitHub(self.held(*runs), [], logs)

    def held(self, *items: tuple[dict, list[dict]]) -> dict[int, tuple[dict, list[dict]]]:
        return {r["id"]: (r, [j | {"run_id": r["id"]} for j in jobs]) for r, jobs in items}

    def test_a_first_pass_a_quiet_one_and_a_re_run(self):
        github = FakeGitHub(self.held(
            (run(1), [job(1, "test", 0, 60, "failure")]),
            (run(2, start=100), [job(2, "test", 100, 160)]),
        ), [pull(5, "feat: a thing", "feature", merged=900)])
        soon = START + timedelta(hours=1)
        report = self.collect(github, soon)
        self.assertEqual((report.runs, report.read, report.pull_requests), (2, 2, 1))
        self.assertEqual((report.behind, report.swept), (False, True))
        self.assertEqual(self.rows("SELECT pr_number, change_type FROM ci_run_facts"), [(5, "feat")] * 2)
        self.assertEqual(self.rows("SELECT * FROM ci_data_quality"), [])
        github.asked.clear()
        report = self.collect(github, soon + timedelta(minutes=5))
        self.assertEqual((report.runs, report.read, report.behind), (0, 0, False))
        self.assertEqual(len(github.asked), 4)
        # Somebody re-runs the first: only that run is read again.
        github.held[1001][0].update(run_attempt=2, run_started_at=at(4000), updated_at=at(4100))
        github.held[1001][1].append(job(3, "test", 4000, 4060, attempt=2))
        github.asked.clear()
        report = self.collect(github, soon + timedelta(minutes=10))
        self.assertEqual((report.runs, report.read), (1, 1))
        self.assertEqual(sum("/jobs" in path for path in github.asked), 1)
        self.assertEqual(self.rows("SELECT job_id, passed_on_retry FROM ci_job_facts ORDER BY 1"),
                         [(1, True), (2, False), (3, False)])

    def test_a_late_re_run_is_found_by_the_daily_re_check(self):
        github = FakeGitHub(self.held((run(1), [job(1, "test", 0, 60, "failure")])), [])
        self.collect(github)
        github.held[1001][0].update(run_attempt=2, run_started_at=at(200_000), updated_at=at(200_100))
        github.held[1001][1].append(job(3, "test", 200_000, 200_060, attempt=2))
        # The passes list only the last day; the first one after 05:00 UTC lists the last 35 days.
        self.assertEqual(self.collect(github, datetime(2026, 3, 5, 4, 0, tzinfo=UTC)).read, 0)
        report = self.collect(github, datetime(2026, 3, 5, 5, 1, tzinfo=UTC))
        self.assertEqual((report.read, report.swept), (1, True))

    def test_a_short_budget_is_carried_on(self):
        github = FakeGitHub(self.held(*((run(n, start=n), [job(n, "test", n, n + 60)]) for n in range(1, 31))), [])
        reads = [self.collect(github, NOW, max_calls=12)]
        self.assertTrue(reads[0].behind)
        self.assertEqual(self.rows("SELECT check_name, problems + %s FROM ci_data_quality", reads[0].read),
                         [("runs_to_read", 30)])
        reads += [self.collect(github, NOW + timedelta(minutes=n), max_calls=12) for n in range(1, 8)]
        self.assertFalse(reads[-1].behind)
        self.assertEqual(sum(report.read for report in reads), 30)
        self.assertEqual(self.rows("SELECT * FROM ci_data_quality"), [])

    def test_one_unreadable_run_holds_only_itself(self):
        github = FakeGitHub(self.held((run(1), [job(1, "test", 0, 60)]), (run(2, start=9), [job(2, "test", 9, 60)])), [])
        github.broken = {1001}
        report = self.collect(github)
        self.assertEqual((report.read, report.unreadable, report.behind), (1, 1, False))
        self.assertIn("502", self.rows("SELECT detail FROM ci_data_quality WHERE check_name = 'runs_without_jobs'")[0][0])
        github.broken = set()
        self.assertEqual(self.collect(github).read, 1)

    def test_what_is_new_in_every_repository_comes_before_the_past_of_any(self):
        github = FakeGitHub(self.held(*(
            (run(n, start=-86_400 * n), [job(n, "test", -86_400 * n, -86_400 * n + 60)]) for n in range(0, 20))), [])
        github.others["octo/web"] = {5000: (run(4000, start=0) | {"id": 5000}, [job(99, "test", 0, 60, run_id=5000)])}
        # Enough to list both and to read four runs of each at most.
        both = {"repositories": (REPO, "octo/web"), "max_calls": 10, "since": date(2026, 2, 1)}
        app, web = self.passes(github, START + timedelta(hours=1), **both)
        jobs = [path.split("/")[-2] for path in github.asked if path.endswith("/jobs")]
        self.assertEqual(jobs[:2], ["1000", "5000"])
        self.assertTrue(app.report.behind)
        self.assertEqual(web.report.read, 1)
        for minutes in range(1, 40):
            passes = self.passes(github, START + timedelta(hours=1, minutes=minutes), **both)
        self.assertEqual([each.report.behind for each in passes], [False, False])
        self.assertEqual(self.rows("SELECT repository, count(*) FROM ci_runs WHERE jobs_as_of IS NOT NULL GROUP BY 1 "
                                   "ORDER BY 1"), [(REPO, 20), ("octo/web", 1)])

    def test_a_repository_that_fails_holds_only_itself(self):
        github = FakeGitHub(self.held((run(1), [job(1, "test", 0, 60)])), [])
        ask = github.default_branch
        with mock.patch.object(github, "default_branch", side_effect=lambda name: ask(name) if name == REPO else
                               self.fail_with(cc.Refused("403 no"))):
            gone, app = self.passes(github, repositories=("octo/gone", REPO))
        self.assertIsInstance(gone.failure, cc.Refused)
        self.assertEqual(app.report.read, 1)

    @staticmethod
    def fail_with(error: Exception):
        raise error

    def test_a_failed_job_names_its_tests(self):
        github = FakeGitHub(self.held(
            (run(1, conclusion="failure"), [
                job(1, "test", 0, 60, "failure"), job(2, "lint", 0, 50, "failure"), job(3, "build", 0, 60, "failure"),
                job(4, "test", 700, 760, attempt=2)]),
        ), [], {1: "2026-03-02T12:00:01.1234567Z  FAIL  src/a.test.ts > sums > adds\n"
                   "2026-03-02T12:00:01.1234567Z AssertionError: expected 3 to be 4\n"
                   "2026-03-02T12:00:01.1234567Z       Tests  1 failed | 7 passed (8)\n", 2: "eslint: 3 problems"})
        report = self.collect(github)
        self.assertEqual((report.logs, report.tests_failed, report.behind), (2, 1, False))
        self.assertEqual(self.rows("SELECT holder, test, kind, message, family, stage, passed_on_retry "
                                   "FROM ci_test_failure_facts"),
                         [("src/a.test.ts", "sums > adds", "failed", "AssertionError: expected 3 to be 4", "test", "pr", True)])
        # GitHub no longer has the build's log. It is not asked for again, nor are the others.
        github.asked.clear()
        self.collect(github, NOW + timedelta(minutes=5))
        self.assertEqual([path for path in github.asked if path.endswith("/logs")], [])

    def test_how_many_tests_ran_each_day(self):
        logs = {number: VITEST.format(ran) for number, ran in {
            11: 30, 12: 12, 21: 30, 22: 10, 41: 30, 42: 8, 101: 25}.items()}
        github = self.daily(4, logs | {n: "ruff: all checks passed" for n in (13, 23, 43)},
                            ("test 1 of 2", 1), ("test 2 of 2", 2), ("lint", 3))
        # Nobody pushed code on the third day, and a pull request ran the tests before the second day's push.
        del github.held[1003]
        github.held[1050] = (run(50, start=-90_000), [job(101, "test", -90_000, -89_000, run_id=1050)])
        for minutes in range(3):
            report = self.collect(github, NOW + timedelta(minutes=minutes), since=date(2026, 2, 20))
        self.assertFalse(report.behind)
        self.assertEqual(self.rows("SELECT day::text, tier, tests, counted FROM ci_test_counts ORDER BY 1"), [
            ("2026-02-27", "test", 38, True), ("2026-02-28", "test", 38, False), ("2026-03-01", "test", 40, True),
            ("2026-03-02", "test", 42, True)])
        self.assertNotIn(101, github.logs_read)
        self.assertEqual(self.rows("SELECT sum(tests_skipped) FROM ci_jobs"), [(6,)])

    def test_a_renamed_job_is_not_counted_beside_its_new_name(self):
        """`test` becomes `unit` and `api` on 1 March, after two days on a pull request; `docs` is new and small."""
        github = FakeGitHub({}, [])

        def push(number: int, day: int, jobs: dict[str, int], **changes) -> None:
            start = -86_400 * day + number
            ids = {number * 10 + place: name for place, name in enumerate(jobs)}
            github.held[1000 + number] = (run(number, start=start, end=start + 600, **changes), [
                job(n, name, start, start + 60, run_id=1000 + number) for n, name in ids.items()])
            github.logs_held.update({n: VITEST.format(jobs[name]) for n, name in ids.items()})

        main = {"event": "push", "head_branch": "main"}
        for day in (4, 3, 2, 1):
            push(day, day, {"test": 100, "e2e": 20}, **main)
            push(10 + day, day, {"unit": 80, "api": 25, "e2e": 20})
        push(20, 1, {"unit": 80, "api": 25, "e2e": 20, "docs": 3}, **main)
        # An open pull request adds a job. It counts once it is merged.
        push(30, 1, {"unit": 80, "api": 25, "e2e": 20, "load": 50}, head_branch="load-tests")
        for minutes in range(4):
            report = self.collect(github, NOW + timedelta(minutes=minutes), since=date(2026, 2, 20))
        self.assertFalse(report.behind)
        self.assertEqual(self.rows("SELECT day::text, string_agg(tier || ' ' || tests, ', ' ORDER BY tier) "
                                   "FROM ci_test_counts GROUP BY day ORDER BY day"), [
            ("2026-02-26", "e2e 20, test 100"), ("2026-02-27", "e2e 20, test 100"), ("2026-02-28", "e2e 20, test 100"),
            ("2026-03-01", "api 25, docs 3, e2e 20, unit 80")])

    def test_jobs_of_one_name_in_two_workflows_are_two_tiers(self):
        github = self.daily(1, {11: VITEST.format(5), 12: VITEST.format(7)}, ("test", 1))
        github.held[1002] = (run(2, workflow_id=8, name="Lint", event="push", head_branch="main"),
                             [job(12, "test", 0, 60, run_id=1002)])
        self.collect(github)
        self.assertEqual(self.rows("SELECT tier, tests FROM ci_test_counts ORDER BY 1"), [("CI / test", 5), ("Lint / test", 7)])

    def test_a_job_that_runs_no_test_is_asked_three_times_and_then_once_a_week(self):
        github = self.daily(20, {n * 10 + 1: "ruff: all checks passed" for n in range(1, 21)}, ("lint", 1))
        for minutes in range(3):
            report = self.collect(github, NOW + timedelta(minutes=minutes), since=date(2026, 2, 1))
        self.assertFalse(report.behind)
        self.assertEqual(github.logs_read, [11, 21, 31])

    def test_no_log_is_read_when_the_settings_say_so_or_the_token_may_not(self):
        github = self.daily(1, {11: VITEST.format(5)}, ("test", 1))
        self.collect(github, log_days=0)
        github.logs_refused = True
        self.assertFalse(self.collect(github).behind)
        self.assertIn("admin rights", self.rows("SELECT detail FROM ci_data_quality WHERE check_name = 'logs_refused'")[0][0])
        self.collect(github)
        self.assertEqual(sum(path.endswith("/logs") for path in github.asked), 1)
        # A day later it tries again, and the problem goes.
        github.logs_refused = False
        self.collect(github, NOW + timedelta(days=1, minutes=1))
        self.assertEqual(self.rows("SELECT tests FROM ci_test_counts"), [(5,)])
        self.assertEqual(self.rows("SELECT * FROM ci_data_quality"), [])

    def test_a_push_waits_for_the_slowest_workflow(self):
        lint = {"workflow_id": 8, "name": "Lint", "head_sha": "sha1"}
        github = FakeGitHub(self.held(
            (run(1, end=600), [job(1, "test", 0, 590)]),
            (run(2, end=60, **lint), [job(2, "lint", 0, 50)]),
            (run(3, start=1000, end=1200, conclusion="failure"), [job(3, "test", 1000, 1190, "failure")]),
        ), [pull(5, "Fix(core)!: x", "feature", merged=5000)])
        self.collect(github)
        both, one = ["CI", "Lint"], ["CI"]
        query = ("SELECT head_sha, wall_seconds, machine_seconds, outcome, first_outcome FROM ci_pushes(%s, %s, %s, %s) "
                 "ORDER BY created_at")
        span = (START - timedelta(days=1), NOW)
        self.assertEqual(self.rows(query, REPO, both, *span),
                         [("sha1", 600, 640, "passed", "passed"), ("sha3", 200, 190, "failed", "failed")])
        self.assertEqual(self.rows(query, REPO, one, *span)[0], ("sha1", 600, 590, "passed", "passed"))
        cost = self.rows("SELECT number, change_type, pushes, failed_pushes, ci_seconds, machine_seconds, "
                         "first_green_seconds FROM ci_pull_request_costs(%s, %s, %s, %s)", REPO, one, *span)
        # The machine time is every workflow's, the wait the chosen one's.
        self.assertEqual(cost, [(5, "fix", 2, 1, 800, 830, 700)])

    def test_a_run_a_newer_push_replaced(self):
        def cancelled(number, start, **changes):
            return run(number, start=start, end=start + 50, conclusion="cancelled", **changes)

        gate = [job(1, "scope", 0, 5), job(2, "test", 5, 30, "cancelled"), job(3, "all green", 31, 33, "failure")]
        github = FakeGitHub(self.held(
            (run(1, end=50, conclusion="failure"), gate),
            (cancelled(2, 40), [job(4, "test", 41, 60, "cancelled")]),
            (cancelled(3, 500), [job(5, "test", 501, 520, "cancelled")]),
            (cancelled(4, 505, head_repository={"full_name": "fork/app"}), [job(6, "test", 506, 520, "cancelled")]),
        ), [])
        self.collect(github)
        # The second replaced the first; nobody replaced the others: a fork's branch of the same name is another branch.
        self.assertEqual(self.rows("SELECT run_number, outcome FROM ci_run_facts ORDER BY 1"),
                         [(1, "superseded"), (2, "cancelled"), (3, "cancelled"), (4, "cancelled")])
        self.assertEqual(self.rows("SELECT outcome, result FROM ci_job_facts WHERE job_id = 3"), [("failed", "cancelled")])

    def test_forks_and_merges_find_their_pull_request(self):
        fork = {"head_repository": {"full_name": "fork/app"}, "head_branch": "patch-1"}
        other = {"head_repository": {"full_name": "other/app"}, "head_branch": "patch-1"}
        merge = {"event": "push", "head_branch": "main", "head_sha": "merged", "head_commit": {"message": "Docs"}}
        github = FakeGitHub(self.held((run(1, **fork), []), (run(2, **other), []), (run(3, **merge), [])), [
            pull(5, "docs: a", "patch-1", repo="fork/app"), pull(6, "approx: b", "patch-1", repo="other/app"),
            pull(7, "perf: c", "speed", merged=300, sha="merged")])
        self.collect(github)
        self.assertEqual(self.rows("SELECT run_number, pr_number, change_type FROM ci_run_facts ORDER BY 1"),
                         [(1, 5, "docs"), (2, 6, "(none)"), (3, 7, "perf")])

    def test_the_schema_can_be_applied_again_and_keeps_the_data(self):
        self.collect(FakeGitHub(self.held((run(1), [job(1, "test", 0, 60)])), []))
        self.assertFalse(self.store.apply_schema(self.schema, "ci_test_reader"))
        self.assertTrue(self.store.apply_schema(self.schema + "\n-- changed", "ci_test_reader"))
        self.assertEqual(self.rows("SELECT count(*) FROM ci_job_facts"), [(1,)])

    def test_another_log_reader_reads_the_failed_jobs_that_named_no_test_again(self):
        self.collect(FakeGitHub(self.held((run(1), [
            job(1, "test", 0, 60, "failure"), job(2, "e2e", 0, 60, "failure"), job(3, "lint", 0, 60)])), [],
            logs={1: "=== short test summary info ===\nFAILED tests/a.py::test_b - no\n1 failed in 1.0s\n", 2: "no test\n"}))
        due = lambda: self.store.failed_logs_due(REPO, NOW - timedelta(days=30))
        self.assertEqual(due(), [])
        self.assertEqual(self.store.read_unnamed_again("one", NOW - timedelta(days=30)), 1)
        self.assertEqual(due(), [2])
        self.assertEqual(self.store.read_unnamed_again("one", NOW - timedelta(days=30)), 0)
        self.assertEqual(self.store.read_unnamed_again("two", NOW + timedelta(days=1)), 0)

    def test_the_reader_can_read_everything_and_write_nothing(self):
        import psycopg

        self.connection.execute("SET ROLE ci_test_reader")
        for name in ("ci_run_facts", "ci_job_facts", "ci_steps", "ci_data_quality", "ci_test_counts", "ci_test_failure_facts",
                     "ci_pushes('a', '{}', now(), now())", "ci_pull_request_costs('a', '{}', now(), now())"):
            self.assertEqual(self.rows(f"SELECT * FROM {name}"), [])
        for statement in ("DELETE FROM ci_runs", "CREATE TABLE x ()", "DROP VIEW ci_data_quality"):
            with self.subTest(statement), self.assertRaises(psycopg.errors.InsufficientPrivilege):
                self.connection.execute(statement)

    def test_a_failure_is_on_the_page_until_the_next_success(self):
        github = FakeGitHub({}, [])
        collector = cc.Collector(self.settings, github, self.store, threading.Event(), clock=lambda: NOW)
        with mock.patch.object(github, "default_branch", side_effect=cc.Refused("401 Bad credentials")), \
                redirect_stdout(io.StringIO()):
            self.assertEqual(cc.cycle(collector), (False, 300))
        problem = "SELECT detail FROM ci_data_quality WHERE check_name = 'collector_failure'"
        self.assertEqual(self.rows(problem), [("401 Bad credentials",)])
        self.collect(github)
        self.assertEqual(self.rows(problem), [])


def load_tests(loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None) -> unittest.TestSuite:
    """Run the log reader's tests with the collector's, which reads the logs."""
    tests.addTests(loader.loadTestsFromModule(test_test_logs))
    return tests


if __name__ == "__main__":
    unittest.main()
