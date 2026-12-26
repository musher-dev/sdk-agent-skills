#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["psycopg[binary]>=3.2"]
# ///
"""Copy GitHub repositories' CI history (workflow runs, jobs, steps, tests and pull requests) into PostgreSQL.

Part of the ci-dashboard Agent Skill (https://github.com/musher-dev/sdk-agent-skills, MIT). Grafana reads what this
writes; schema.sql, beside this file, holds the tables and says what each column and view means, and test_logs.py reads
what a job's log says of its tests.

It only reads from GitHub, with one token, and writes only to the one database. It needs Python 3.11 or later and
psycopg 3.

Usage:
    python3 ci_collector.py            run until stopped, one pass every CI_INTERVAL_SECONDS
    python3 ci_collector.py --once     make passes until nothing is left to read, then exit (for your own scheduler)
    python3 ci_collector.py --check    test the token, the repositories and the database, write nothing, then exit

Settings, all from the environment:
    CI_REPOSITORIES            OWNER/NAME, or several separated by commas. Required.
    GITHUB_TOKEN               a token that can read Actions and pull requests there; or GITHUB_TOKEN_FILE, its path
    DATABASE_URL               postgresql://user:password@host:5432/name; or DATABASE_URL_FILE, its path
    CI_SINCE                   first day to copy, YYYY-MM-DD; the default is 30 days before today
    CI_INTERVAL_SECONDS        seconds between passes, 60 or more (300)
    CI_READER_ROLE             a database role to grant SELECT on the tables and views: the one Grafana signs in as
    CI_RELEASE_BRANCH_PATTERN  a pull request from a branch this matches is a release, not a change
    CI_RELEASE_COMMIT_PATTERN  the same for a pull request's or commit's title
    CI_SHARD_PATTERN           how a job's name says it is one shard of many: groups `family`, `shard` and `shards`
    CI_KEEP_STEPS_DAYS         days to keep steps, by far the largest table (120); runs and jobs are kept for good
    CI_LOG_DAYS                how many days back to read jobs' logs for their tests (30); 0 reads no log
    CI_MAX_CALLS               GitHub calls one pass over a repository may make (400)
    CI_RATE_FLOOR              stop a pass when the token has fewer calls than this left in the hour (1500)
    GITHUB_API_URL             for GitHub Enterprise Server, https://HOST/api/v3

A cycle begins with what is new in every repository: it lists each one's workflows, the runs of the last day and the
pull requests updated since the last cycle. Then it reads, for all repositories in turns, first the last day, then the
last 2 days, the last 4, and so on, down to CI_SINCE. So a repository's past never holds up another's present, and all
of them fill up together. Of each such window it reads

  1. the jobs of each finished run not read since it last changed, newest first,
  2. the logs of its failed jobs, for the tests they name,
  3. for each job and finished day, the log of one run in which it passed, for how many tests ran,
  4. the days not listed yet: once a day the last 35 again, because a run can be re-run for 30 days, and then further
     back.

Every write can be repeated safely, so a cycle that is cut short is carried on by the next.

What each run's rows say, beyond what GitHub answers:

  family, shard     a job's name without its shard: `test (2, 4)` and `test 2 of 4` are shard 2 of 4 of `test`
  outcome           of a job: passed, failed, cancelled, skipped or neutral. A cancelled job with a step that failed
                    before any was cancelled failed: that is how a job reads when it stops its own run
  runner_seconds    the machine time a job used, cancelled or not; duration_seconds is only for a job that passed or
                    failed
  carried           a copy of an earlier attempt's job, which GitHub lists again when only some jobs are re-run. It
                    did not run again and costs nothing
  is_gate           a job that only waits for the others, such as a required "all green" check: it started once every
                    other job had ended, after at least two of them, and took a minute at most
  finisher_job_id   the job of an attempt, gates aside, that ended last: what the attempt waited for
  stage             pr, release_pr, main (the default branch), release, merge_queue, or background for the rest
  outcome           of a run: GitHub's conclusion, except that a cancelled run with a failed job failed, and a run
                    GitHub still calls unfinished a day later takes its jobs' outcome, or is stuck
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import http.client
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from datetime import time as day_time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import test_logs

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence

    import psycopg

SCHEMA = Path(__file__).with_name("schema.sql")
API_VERSION = "2022-11-28"
USER_AGENT = "ci-dashboard-collector"
REQUEST_TIMEOUT = 30
PER_PAGE = 100
# GitHub answers at most this many runs to a listing filtered by date; a fuller day is listed hour by hour.
FILTERED_LISTING_CAP = 1_000
MAX_LISTING_PAGES = 50
MAX_PULL_PAGES = 100

LOOKBACK = timedelta(hours=24)
OVERLAP = timedelta(hours=1)
SWEEP_DAYS = 35
SWEEP_AFTER = day_time(5, 0)
STUCK_AFTER = timedelta(hours=24)
# The last so many days, one window after the other, and at last everything back to CI_SINCE.
WINDOWS = (1, 2, 4, 7, 14, 30, None)
# After its listings a cycle reads for so long, so that what is new is listed again soon.
MAX_READ_SECONDS = 240
JOBS_BATCH = 25
LOGS_BATCH = 10
MAX_LOG_SECONDS = 60
MAX_LOG_READS = 5
LOGS_REFUSED_FOR = timedelta(days=1)
# How many tests ran is read from about this many logs for each day of a repository, test jobs' first.
COUNTED_LOGS_A_DAY = 100
# After this many days' logs without a total a job is taken to run no test, and asked again only so many days later.
SILENT_READS = 3
SILENT_DAYS = 7
MAX_FAILURES_IN_A_ROW = 5
BEHIND_DELAY = 30
DATABASE_RETRY_DELAY = 30

GATE_MAX_SECONDS = 60
GATE_MIN_FANIN = 2
FAILED = frozenset({"failure", "timed_out", "startup_failure"})
PULL_REQUEST_EVENTS = ("pull_request", "pull_request_target")
RELEASE_BRANCH = r"^(release-please--|changeset-release/)"
RELEASE_COMMIT = r"^(chore\(release\)|chore(\([^)]*\))?: release\b|Version Packages\b)"
SHARD = (
    r"^(?P<family>.+?)\s+(?:"
    r"\(?(?P<a>\d+|\*)\s+of\s+(?P<b>\d+|\*)\)?"  # `test 2 of 4`; `* of *` is a matrix job skipped before it had numbers
    r"|\(?(?P<c>\d+)\s?/\s?(?P<d>\d+)\)?"  # `test 2/4`, `test (2/4)`
    r"|\((?P<e>\d+),\s*(?P<f>\d+)\)"  # `test (2, 4)`, a matrix of shard and total
    r")$"
)
MERGED_PULL_REQUEST = re.compile(r"^Merge pull request #(\d+) from |\(#(\d+)\)\s*$")
TAG = re.compile(r"^v?\d+\.\d+\.\d+")
TEMPLATE = re.compile(r"\$\{\{.*?\}\}")


class CollectorError(Exception):
    """Something this pass cannot get past; the next pass tries again."""


class SettingsError(CollectorError):
    """A setting is missing or cannot be used."""


class GitHubError(CollectorError):
    """GitHub did not answer as asked."""


class RateLimited(GitHubError):
    """GitHub asked to be left alone for `wait` seconds."""

    def __init__(self, message: str, wait: float):
        super().__init__(message)
        self.wait = wait


class Refused(GitHubError):
    """GitHub refused the token."""


class Missing(GitHubError):
    """GitHub says there is no such thing, or that the token may not see it."""


class ShapeError(CollectorError):
    """GitHub answered something this script does not know how to read."""


# --- settings and the log ----------------------------------------------------------------


@dataclass(frozen=True)
class Rules:
    """How names are read: the parts of a repository's conventions that are settings."""

    release_branch: re.Pattern[str] = re.compile(RELEASE_BRANCH)
    release_commit: re.Pattern[str] = re.compile(RELEASE_COMMIT)
    shard: re.Pattern[str] = re.compile(SHARD)


@dataclass(frozen=True)
class Settings:
    repositories: tuple[str, ...]
    token: str = field(repr=False)
    database_url: str = field(repr=False)
    api_url: str = "https://api.github.com"
    since: date | None = None
    interval: int = 300
    reader_role: str | None = None
    keep_steps: timedelta = timedelta(days=120)
    log_days: int = 30
    max_calls: int = 400
    rate_floor: int = 1_500
    rules: Rules = Rules()

    def first_day(self, now: datetime) -> date:
        return self.since or (now - timedelta(days=30)).date()

    @classmethod
    def from_environment(cls, environment: Mapping[str, str]) -> Settings:
        def optional(name: str) -> str | None:
            return environment.get(name, "").strip() or None

        def secret(name: str) -> str:
            path = optional(f"{name}_FILE")
            try:
                value = Path(path).read_text(encoding="utf-8").strip() if path else optional(name)
            except OSError as error:
                raise SettingsError(f"{name}_FILE cannot be read: {error.strerror}") from None
            if not value:
                raise SettingsError(f"{name} is not set")
            return value

        def number(name: str, default: int, least: int) -> int:
            value = optional(name)
            if value is None:
                return default
            if not value.isdigit() or int(value) < least:
                raise SettingsError(f"{name} must be a whole number, {least} or more")
            return int(value)

        def pattern(name: str, default: str, groups: Sequence[str] = ()) -> re.Pattern[str]:
            try:
                compiled = re.compile(optional(name) or default)
            except re.error as error:
                raise SettingsError(f"{name} is not a regular expression: {error}") from None
            if optional(name) and any(group not in compiled.groupindex for group in groups):
                raise SettingsError(f"{name} needs the named groups {', '.join(groups)}")
            return compiled

        repositories = tuple(dict.fromkeys(
            name.strip() for name in (optional("CI_REPOSITORIES") or "").split(",") if name.strip()))
        if not repositories:
            raise SettingsError("CI_REPOSITORIES is not set: OWNER/NAME, or several separated by commas")
        for name in repositories:
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", name):
                raise SettingsError(f"CI_REPOSITORIES: {name!r} is not OWNER/NAME")
        since = optional("CI_SINCE")
        try:
            first_day = date.fromisoformat(since) if since else None
        except ValueError:
            raise SettingsError(f"CI_SINCE: {since!r} is not a day such as 2026-01-31") from None
        api_url = (optional("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
        if not api_url.startswith("https://"):
            raise SettingsError("GITHUB_API_URL must start with https://, because the token is sent to it")
        return cls(
            repositories=repositories,
            token=secret("GITHUB_TOKEN"),
            database_url=secret("DATABASE_URL"),
            api_url=api_url,
            since=first_day,
            interval=number("CI_INTERVAL_SECONDS", 300, 60),
            reader_role=optional("CI_READER_ROLE"),
            keep_steps=timedelta(days=number("CI_KEEP_STEPS_DAYS", 120, 1)),
            log_days=number("CI_LOG_DAYS", 30, 0),
            max_calls=number("CI_MAX_CALLS", 400, 10),
            rate_floor=number("CI_RATE_FLOOR", 1_500, 0),
            rules=Rules(
                release_branch=pattern("CI_RELEASE_BRANCH_PATTERN", RELEASE_BRANCH),
                release_commit=pattern("CI_RELEASE_COMMIT_PATTERN", RELEASE_COMMIT),
                shard=pattern("CI_SHARD_PATTERN", SHARD, ("family", "shard")),
            ),
        )


class Log:
    """One line of plain text for each event, with every secret it knows blanked out."""

    def __init__(self) -> None:
        self._secrets: tuple[str, ...] = ()

    def hide(self, settings: Settings) -> None:
        secrets = {settings.token, settings.database_url}
        try:
            password = urllib.parse.urlsplit(settings.database_url).password
        except ValueError:
            password = None
        if password:
            secrets |= {password, urllib.parse.unquote(password)}
        self._secrets = tuple(sorted(secrets, key=len, reverse=True))

    def clean(self, message: object) -> str:
        text = " ".join(str(message).split())
        for secret in self._secrets:
            text = text.replace(secret, "***")
        return text

    def __call__(self, message: object) -> None:
        print(f"{format_time(utc_now())} {self.clean(message)}", flush=True)


log = Log()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def parse_time(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError(f"{value!r} is not a time")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def format_time(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- what one run means --------------------------------------------------------------------


@dataclass(frozen=True)
class Step:
    number: int
    name: str
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None

    @property
    def duration_seconds(self) -> int | None:
        return _seconds(self.started_at, self.completed_at)


@dataclass(frozen=True)
class Job:
    job_id: int
    run_id: int
    run_attempt: int
    name: str
    family: str
    shard: int | None
    shards: int | None
    status: str
    conclusion: str | None
    outcome: str | None
    executed: bool
    created_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    runner_name: str | None
    labels: list[str]
    failed_step: str | None
    html_url: str
    steps: tuple[Step, ...]
    carried: bool = False
    is_gate: bool = False
    start_offset_seconds: int | None = None
    end_offset_seconds: int | None = None

    @property
    def ran(self) -> bool:
        return self.executed and not self.carried

    @property
    def runner_seconds(self) -> int | None:
        return _seconds(self.started_at, self.completed_at) if self.ran else None

    @property
    def duration_seconds(self) -> int | None:
        return self.runner_seconds if self.outcome in ("passed", "failed") else None

    @property
    def queue_seconds(self) -> int | None:
        return _seconds(self.created_at, self.started_at) if self.ran else None


@dataclass(frozen=True)
class Attempt:
    run_id: int
    run_attempt: int
    started_at: datetime | None
    completed_at: datetime | None
    outcome: str | None
    echo_failure: bool
    wall_seconds: int | None
    queue_seconds: int | None
    machine_seconds: int
    jobs: int
    executed_jobs: int
    finisher_job_id: int | None


@dataclass(frozen=True)
class Run:
    run_id: int
    repository: str
    workflow_id: int
    workflow_name: str
    run_number: int
    run_attempt: int
    event: str
    head_repository: str | None
    head_branch: str | None
    head_sha: str
    title: str
    commit_title: str | None
    pr_number: int | None
    stage: str
    actor_login: str | None
    status: str
    conclusion: str | None
    created_at: datetime
    run_started_at: datetime | None
    updated_at: datetime
    html_url: str


@dataclass(frozen=True)
class History:
    run: Run
    outcome: str | None
    github_status_stale: bool
    attempts: tuple[Attempt, ...]
    jobs: tuple[Job, ...]


def _seconds(start: datetime | None, end: datetime | None) -> int | None:
    return None if start is None or end is None else max(0, round((end - start).total_seconds()))


def _offset(start: datetime | None, at: datetime | None) -> int | None:
    return None if start is None or at is None else round((at - start).total_seconds())


def _time(value: Any) -> datetime | None:
    return None if value is None else parse_time(value)


def _int(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{value!r} is not a whole number")
    return value


def _text(value: Any) -> str | None:
    # PostgreSQL text cannot hold a NUL character.
    return None if value is None else str(value).replace("\x00", "")


def _get(item: Any, *path: str) -> Any:
    for key in path:
        item = item.get(key) if isinstance(item, dict) else None
    return item


READING = (KeyError, TypeError, ValueError, AttributeError, IndexError)


def family_of(name: str, rules: Rules) -> tuple[str, int | None, int | None]:
    """A job's name without its shard, its shard and how many there are."""
    # A matrix job that is skipped before GitHub expands it keeps its template in its name, sometimes cut short.
    plain = re.sub(r"\$\{\{.*$", "*", TEMPLATE.sub("*", name)).strip()
    match = rules.shard.match(plain)
    if match is None:
        return plain, None, None
    groups = match.groupdict()
    shard = groups.get("shard") or groups.get("a") or groups.get("c") or groups.get("e")
    shards = groups.get("shards") or groups.get("b") or groups.get("d") or groups.get("f")
    number = int(shard) if shard and shard.isdigit() else None
    total = int(shards) if shards and shards.isdigit() else None
    if number is not None and total is not None and (total < 2 or number > total):
        return plain, None, None
    return match["family"].strip(), number, total


def stage_of(event: str, branch: str | None, own: bool, title: str | None, default_branch: str, rules: Rules) -> str:
    """Where a run sits in a change's life. `own` is false for a run of a fork's commit."""
    release = bool(title and rules.release_commit.search(title))
    if event in PULL_REQUEST_EVENTS:
        return "release_pr" if own and rules.release_branch.search(branch or "") else "pr"
    if event == "merge_group":
        return "merge_queue"
    if event == "release":
        return "release"
    if event in ("push", "workflow_run") and own and branch == default_branch:
        return "release" if release else "main"
    if event == "push" and TAG.match(branch or ""):
        return "release"
    return "background"


def run_from_api(repository: str, item: Any, default_branch: str, rules: Rules) -> Run:
    try:
        message = _text(_get(item, "head_commit", "message"))
        commit_title = message.split("\n", 1)[0] if message else None
        event = str(item["event"])
        branch = _text(item.get("head_branch"))
        head_repository = _text(_get(item, "head_repository", "full_name"))
        own = head_repository is not None and head_repository.lower() == repository.lower()
        stage = stage_of(event, branch, own, commit_title, default_branch, rules)
        number = None
        if event in PULL_REQUEST_EVENTS:
            # GitHub can list a pull request of another repository here, when a fork syncs from this one.
            number = next((_int(pull["number"]) for pull in item.get("pull_requests") or []
                           if str(_get(pull, "base", "repo", "url") or "").lower().endswith(f"/{repository.lower()}")),
                          None)
        elif stage in ("main", "release") and commit_title:
            merged = MERGED_PULL_REQUEST.search(commit_title)
            number = int(merged[1] or merged[2]) if merged else None
        return Run(
            run_id=_int(item["id"]),
            repository=repository,
            workflow_id=_int(item["workflow_id"]),
            workflow_name=_text(item.get("name")) or "",
            run_number=_int(item["run_number"]),
            run_attempt=_int(item.get("run_attempt", 1)),
            event=event,
            head_repository=head_repository,
            head_branch=branch,
            head_sha=str(item["head_sha"]),
            title=_text(item.get("display_title") or item.get("name")) or "",
            commit_title=commit_title,
            pr_number=number,
            stage=stage,
            actor_login=_text(_get(item, "actor", "login")),
            status=str(item["status"]),
            conclusion=_text(item.get("conclusion")),
            created_at=parse_time(item["created_at"]),
            run_started_at=_time(item.get("run_started_at")),
            updated_at=parse_time(item["updated_at"]),
            html_url=_text(item.get("html_url")) or "",
        )
    except READING as error:
        raise ShapeError(f"a workflow run has an unexpected shape: {error!r}") from None


def _job_outcome(status: str, conclusion: str | None, steps: Iterable[Step]) -> str | None:
    if status != "completed":
        return None
    if conclusion == "success":
        return "passed"
    if conclusion in FAILED:
        return "failed"
    if conclusion == "cancelled":
        # The first step that did not go well says which came first: a failure, or the cancel.
        first = next((step.conclusion for step in steps if step.conclusion in ("failure", "cancelled")), None)
        return "failed" if first == "failure" else "cancelled"
    return "skipped" if conclusion == "skipped" else "neutral"


def job_from_api(item: Any, rules: Rules) -> Job:
    try:
        steps = tuple(
            Step(
                number=_int(step["number"]),
                name=_text(step["name"]) or "",
                status=str(step["status"]),
                conclusion=_text(step.get("conclusion")),
                started_at=_time(step.get("started_at")),
                completed_at=_time(step.get("completed_at")),
            )
            for step in item.get("steps") or []
        )
        name = _text(item["name"]) or ""
        family, shard, shards = family_of(name, rules)
        status, conclusion = str(item["status"]), _text(item.get("conclusion"))
        runner = _text(item.get("runner_name")) or None
        return Job(
            job_id=_int(item["id"]),
            run_id=_int(item["run_id"]),
            run_attempt=_int(item.get("run_attempt", 1)),
            name=name,
            family=family,
            shard=shard,
            shards=shards,
            status=status,
            conclusion=conclusion,
            outcome=_job_outcome(status, conclusion, steps),
            executed=runner is not None or bool(steps),
            created_at=_time(item.get("created_at")),
            started_at=_time(item.get("started_at")),
            completed_at=_time(item.get("completed_at")),
            runner_name=runner,
            labels=[_text(label) or "" for label in item.get("labels") or ()],
            failed_step=next((step.name for step in steps if step.conclusion == "failure"), None),
            html_url=_text(item.get("html_url")) or "",
            steps=steps,
        )
    except READING as error:
        raise ShapeError(f"a job has an unexpected shape: {error!r}") from None


def _gates(jobs: Sequence[Job]) -> set[int]:
    """The attempt's gates. A job carried over from an earlier attempt counts among those a gate waited for."""
    executed = [job for job in jobs if job.executed and job.started_at and job.completed_at]
    # A job cancelled before it got a machine was waited for all the same.
    never_ran = [job.completed_at for job in jobs
                 if not job.executed and job.outcome == "cancelled" and job.completed_at]
    # A job that started only once every other had ended waits for the gate too, so it does not keep the gate from
    # being one, however long it runs.
    last = {job.job_id for job in executed
            if all(other.completed_at <= job.started_at for other in executed if other is not job)}
    gates: set[int] = set()
    # Gates can wait for gates, so go round until no more are found.
    while True:
        found = set()
        for job in executed:
            if job.carried or job.job_id in gates:
                continue
            others = [other for other in executed if other is not job and other.job_id not in gates | last]
            waited_for = len(others) + sum(1 for ended in never_ran if ended <= job.started_at)
            if (waited_for >= GATE_MIN_FANIN
                    and (_seconds(job.started_at, job.completed_at) or 0) <= GATE_MAX_SECONDS
                    and all(other.completed_at <= job.started_at for other in others)):
                found.add(job.job_id)
        if not found:
            return gates
        gates |= found


def _attempt_outcome(jobs: Sequence[Job]) -> tuple[str | None, bool]:
    """The attempt's outcome from its jobs, and whether a gate's failure only repeats that a job was cancelled."""
    if not jobs or any(job.outcome is None for job in jobs):
        return None, False
    outcomes = {job.outcome for job in jobs if not job.is_gate}
    gate_failed = any(job.is_gate and job.outcome == "failed" for job in jobs)
    if "failed" in outcomes:
        return "failed", False
    if "cancelled" in outcomes:
        return "cancelled", gate_failed
    return ("failed" if gate_failed else "passed"), False


def _attempt(run: Run, number: int, jobs: Sequence[Job], earlier: Sequence[Job]) -> tuple[Attempt, list[Job]]:
    ran_before = {(job.name, job.started_at, job.completed_at) for job in earlier if job.started_at}
    marked = [replace(job, carried=(job.name, job.started_at, job.completed_at) in ran_before) for job in jobs]
    gates = _gates(marked)
    marked = [replace(job, is_gate=job.job_id in gates) for job in marked]
    outcome, echo_failure = _attempt_outcome(marked)
    started_at = min((job.created_at for job in marked if job.created_at), default=None)
    last_ended = max((job.completed_at for job in marked if not job.carried and job.completed_at), default=None)
    completed_at = last_ended if outcome else None
    if number == run.run_attempt and run.run_started_at and (not started_at or run.run_started_at <= started_at):
        started_at = run.run_started_at
        if run.status == "completed" and (not last_ended or run.updated_at >= last_ended):
            completed_at = run.updated_at
    placed = [
        replace(job, start_offset_seconds=_offset(started_at, job.started_at),
                end_offset_seconds=_offset(started_at, job.completed_at)) if job.ran else job
        for job in marked
    ]
    ran = [job for job in placed if job.ran]
    finisher = max((job for job in ran if not job.is_gate and job.completed_at),
                   key=lambda job: (job.completed_at, job.job_id), default=None)
    first_start = min((job.started_at for job in ran if job.started_at), default=None)
    return Attempt(
        run_id=run.run_id,
        run_attempt=number,
        started_at=started_at,
        completed_at=completed_at,
        outcome=outcome,
        echo_failure=echo_failure,
        wall_seconds=_seconds(started_at, completed_at) if outcome in ("passed", "failed") else None,
        queue_seconds=_seconds(started_at, first_start),
        machine_seconds=sum(job.runner_seconds or 0 for job in ran),
        jobs=len(placed),
        executed_jobs=len(ran),
        finisher_job_id=finisher.job_id if finisher else None,
    ), placed


def run_outcome(run: Run, latest: Attempt | None, now: datetime) -> tuple[str | None, bool]:
    """The run's outcome, and whether GitHub still calls it unfinished though its jobs have all ended."""
    jobs_say = latest.outcome if latest else None
    if run.status == "completed":
        if run.conclusion == "success":
            return "passed", False
        if run.conclusion in FAILED:
            return "failed", False
        if run.conclusion == "cancelled":
            return ("failed" if jobs_say == "failed" else "cancelled"), False
        return ("skipped" if run.conclusion == "skipped" else "neutral"), False
    if now - run.created_at < STUCK_AFTER:
        return None, False
    return (jobs_say, True) if jobs_say else ("stuck", False)


def history_of(run: Run, jobs: Iterable[Job], now: datetime) -> History:
    """The run with every attempt's jobs placed, its attempts and its outcome."""
    by_attempt: dict[int, dict[int, Job]] = {}
    for job in jobs:
        if job.run_id != run.run_id:
            raise ShapeError(f"job {job.job_id} belongs to run {job.run_id}, not {run.run_id}")
        by_attempt.setdefault(job.run_attempt, {})[job.job_id] = job
    attempts: list[Attempt] = []
    placed: list[Job] = []
    for number in sorted(by_attempt):
        attempt, attempt_jobs = _attempt(run, number, list(by_attempt[number].values()), placed)
        attempts.append(attempt)
        placed.extend(attempt_jobs)
    latest = attempts[-1] if attempts and attempts[-1].run_attempt == run.run_attempt else None
    outcome, stale = run_outcome(run, latest, now)
    if latest and outcome not in (None, "stuck", latest.outcome):
        # GitHub's conclusion wins: it knows, say, which job was allowed to fail.
        wall = _seconds(latest.started_at, latest.completed_at) if outcome in ("passed", "failed") else None
        attempts[-1] = replace(latest, outcome=outcome, wall_seconds=wall)
    return History(run, outcome, stale, tuple(attempts), tuple(placed))


def pull_request_from_api(repository: str, item: Any, rules: Rules) -> dict[str, Any]:
    try:
        head_repository = _text(_get(item, "head", "repo", "full_name"))
        head_ref, title = str(item["head"]["ref"]), _text(item["title"]) or ""
        own = head_repository is not None and head_repository.lower() == repository.lower()
        return {
            "repository": repository,
            "number": _int(item["number"]),
            "title": title,
            "author_login": _text(_get(item, "user", "login")),
            "is_bot": _get(item, "user", "type") == "Bot",
            "draft": bool(item.get("draft")),
            "head_repository": head_repository,
            "head_ref": head_ref,
            "base_ref": str(item["base"]["ref"]),
            "is_release": bool(own and (rules.release_branch.search(head_ref) or rules.release_commit.search(title))),
            "created_at": parse_time(item["created_at"]),
            "updated_at": parse_time(item["updated_at"]),
            "closed_at": _time(item.get("closed_at")),
            "merged_at": _time(item.get("merged_at")),
            "merge_commit_sha": _text(item.get("merge_commit_sha")),
            "html_url": _text(item.get("html_url")) or "",
        }
    except READING as error:
        raise ShapeError(f"a pull request has an unexpected shape: {error!r}") from None


# --- GitHub -----------------------------------------------------------------------------------


class _SameHostRedirects(urllib.request.HTTPRedirectHandler):
    """Follow a redirect (GitHub sends one for a renamed repository) only to the host the token is for."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ANN001, ANN201, PLR0913
        if urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            raise urllib.error.HTTPError(req.full_url, code, "redirected to another host", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class GitHub:
    """GitHub's REST API, read only. No call is retried here: the next pass is the retry."""

    def __init__(self, token: str, api_url: str = "https://api.github.com",
                 opener: Callable[..., Any] | None = None, clock: Callable[[], float] = time.time):
        self._token = token
        self._api_url = api_url
        self._open = opener or urllib.request.build_opener(_SameHostRedirects).open
        self._clock = clock
        self.calls = 0
        self.remaining: int | None = None
        self.resets_at: float | None = None

    def get(self, path: str, **query: Any) -> Any:
        request = self._request(path, query)
        self.calls += 1
        try:
            with self._open(request, timeout=REQUEST_TIMEOUT) as response:
                self._note(response.headers)
                return json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                raise self._refusal(error, path) from None
        except (OSError, http.client.HTTPException) as error:
            raise GitHubError(f"GET {path}: no answer from GitHub ({type(error).__name__})") from None
        except ValueError:
            raise GitHubError(f"GET {path}: GitHub's answer is not JSON") from None

    def _request(self, path: str, query: Mapping[str, Any] | None = None) -> urllib.request.Request:
        url = f"{self._api_url}/{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        return urllib.request.Request(url, headers={  # noqa: S310 - the settings allow only https
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": API_VERSION,
        })

    def log_tail(self, repository: str, job_id: int) -> bytes:
        """A job's log, a long one's end and what before it may tell of a test. GitHub answers with an address in a storage outside it that opens
        without the token, which is never sent there."""
        path = f"repos/{repository}/actions/jobs/{job_id}/logs"
        self.calls += 1
        try:
            try:
                with self._open(self._request(path), timeout=REQUEST_TIMEOUT) as response:
                    self._note(response.headers)
                    return self._tail(response, path)
            except urllib.error.HTTPError as error:
                with error:
                    address = error.headers.get("Location", "") if 300 <= error.code < 400 else None
                    if address is None:
                        raise self._refusal(error, path) from None
                    self._note(error.headers)
            if not address.startswith("https://"):
                raise GitHubError(f"GET {path}: GitHub's answer names no address to read the log from")
            request = urllib.request.Request(address, headers={"User-Agent": USER_AGENT})  # noqa: S310 - checked above
            with self._open(request, timeout=REQUEST_TIMEOUT) as response:
                return self._tail(response, path)
        except urllib.error.HTTPError as error:
            # The log's storage: its address holds a signature, so nothing of it is said.
            with error:
                kind = Missing if error.code in (404, 410) else GitHubError
                raise kind(f"GET {path}: the log's storage answered {error.code}") from None
        except (OSError, http.client.HTTPException) as error:
            raise GitHubError(f"GET {path}: no answer from GitHub ({type(error).__name__})") from None

    @staticmethod
    def _tail(response: Any, path: str) -> bytes:
        def chunks() -> Iterator[bytes]:
            deadline = time.monotonic() + MAX_LOG_SECONDS
            while chunk := response.read(256 * 1024):
                if time.monotonic() > deadline:
                    raise GitHubError(f"GET {path}: the log took over {MAX_LOG_SECONDS} seconds")
                yield chunk

        return test_logs.shorten(chunks())

    def _note(self, headers: Any) -> None:
        remaining, resets_at = headers.get("X-RateLimit-Remaining"), headers.get("X-RateLimit-Reset")
        if remaining and remaining.isdigit():
            self.remaining = int(remaining)
        if resets_at and resets_at.isdigit():
            self.resets_at = float(resets_at)

    def _refusal(self, error: urllib.error.HTTPError, path: str) -> GitHubError:
        self._note(error.headers)
        try:
            message = str(json.loads(error.read()).get("message", ""))[:300]
        except (ValueError, AttributeError, OSError, http.client.HTTPException):
            message = ""
        what = f"GET {path}: {error.code} {message or error.reason}"
        retry_after = error.headers.get("Retry-After")
        limited = error.code == 429 or (
            error.code == 403 and (retry_after or self.remaining == 0 or "rate limit" in message.lower()))
        if limited:
            return RateLimited(what, self._wait(retry_after))
        if error.code in (401, 403):
            return Refused(what)
        if error.code in (404, 410):
            return Missing(what)
        return GitHubError(what)

    def _wait(self, retry_after: str | None) -> float:
        """How long GitHub asked to be left alone: between a minute and an hour."""
        wait = 60.0
        if retry_after and retry_after.isdigit():
            wait = float(retry_after)
        elif retry_after:
            try:
                wait = email.utils.parsedate_to_datetime(retry_after).timestamp() - self._clock()
            except ValueError:
                pass
        elif self.remaining == 0 and self.resets_at:
            wait = self.resets_at - self._clock() + 5
        return min(max(wait, 60.0), 3_600.0)

    def default_branch(self, repository: str) -> str:
        answer = self.get(f"repos/{repository}")
        branch, name = _get(answer, "default_branch"), _get(answer, "full_name")
        if not isinstance(branch, str) or not isinstance(name, str):
            raise ShapeError(f"{repository} has no default branch")
        if name.lower() != repository.lower():
            raise CollectorError(f"{repository} is called {name} now; change CI_REPOSITORIES")
        return branch

    def workflows(self, repository: str) -> list[Any]:
        return self._all(f"repos/{repository}/actions/workflows", "workflows")

    def runs(self, repository: str, page: int, created: str | None = None) -> tuple[list[Any], int]:
        query = {"per_page": PER_PAGE, "page": page} | ({"created": created} if created else {})
        return self._page(f"repos/{repository}/actions/runs", "workflow_runs", query)

    def jobs(self, repository: str, run_id: int) -> list[Any]:
        """Every attempt's jobs."""
        return self._all(f"repos/{repository}/actions/runs/{run_id}/jobs", "jobs", filter="all")

    def pulls(self, repository: str, page: int) -> list[Any]:
        answer = self.get(f"repos/{repository}/pulls", state="all", sort="updated", direction="desc",
                          per_page=PER_PAGE, page=page)
        if not isinstance(answer, list):
            raise ShapeError(f"{repository}'s pull requests are not a list")
        return answer

    def _page(self, path: str, key: str, query: Mapping[str, Any]) -> tuple[list[Any], int]:
        answer = self.get(path, **query)
        items, total = _get(answer, key), _get(answer, "total_count")
        if not isinstance(items, list) or not isinstance(total, int):
            raise ShapeError(f"GET {path}: the answer has no {key}")
        return items, total

    def _all(self, path: str, key: str, **query: Any) -> list[Any]:
        found: list[Any] = []
        for page in range(1, MAX_LISTING_PAGES + 1):
            items, total = self._page(path, key, query | {"per_page": PER_PAGE, "page": page})
            found.extend(items)
            if not items or len(found) >= total:
                break
        return found


# --- the database -----------------------------------------------------------------------------


def _upsert(table: str, key: Sequence[str], columns: Sequence[str], where: str = "") -> str:
    changed = ", ".join(f"{name} = EXCLUDED.{name}" for name in columns if name not in key)
    return (f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(f'%({name})s' for name in columns)}) "
            f"ON CONFLICT ({', '.join(key)}) DO UPDATE SET {changed} {where}")


EVER = datetime(1970, 1, 1, tzinfo=timezone.utc)
RUN_COLUMNS = tuple(Run.__dataclass_fields__)
JOB_COLUMNS = (
    "job_id", "run_id", "run_attempt", "name", "family", "shard", "shards", "status", "conclusion", "outcome",
    "executed", "carried", "is_gate", "created_at", "started_at", "completed_at", "duration_seconds", "runner_seconds",
    "queue_seconds", "start_offset_seconds", "end_offset_seconds", "runner_name", "labels", "failed_step", "html_url",
)
STEP_COLUMNS = ("job_id", "number", "name", "status", "conclusion", "started_at", "completed_at", "duration_seconds")
PULL_COLUMNS = (
    "repository", "number", "title", "author_login", "is_bot", "draft", "head_repository", "head_ref", "base_ref",
    "is_release", "created_at", "updated_at", "closed_at", "merged_at", "merge_commit_sha", "html_url",
)
UPSERT_RUN = _upsert("ci_runs", ["run_id"], (*RUN_COLUMNS, "outcome", "github_status_stale"))
UPSERT_ATTEMPT = _upsert("ci_run_attempts", ["run_id", "run_attempt"], tuple(Attempt.__dataclass_fields__))
UPSERT_JOB = _upsert("ci_jobs", ["job_id"], JOB_COLUMNS)
UPSERT_STEP = _upsert("ci_steps", ["job_id", "number"], STEP_COLUMNS)
UPSERT_PULL = _upsert("ci_pull_requests", ["repository", "number"], PULL_COLUMNS,
                      "WHERE EXCLUDED.updated_at >= ci_pull_requests.updated_at")
UPSERT_WORKFLOW = _upsert("ci_workflows", ["repository", "workflow_id"],
                          ("repository", "workflow_id", "name", "path", "state"))
RUNS_DUE = ("repository = %s AND created_at >= %s AND status = 'completed' "
            "AND jobs_as_of IS DISTINCT FROM updated_at")
# The logs of the jobs that failed, newest first. A gate only repeats what other jobs' logs say.
FAILED_LOGS_DUE = """
SELECT j.job_id
FROM ci_jobs AS j
JOIN ci_runs AS r ON r.run_id = j.run_id
WHERE r.repository = %(repository)s AND r.created_at >= %(since)s
  AND j.outcome = 'failed' AND j.executed AND NOT j.carried AND NOT j.is_gate
  AND j.log_read_at IS NULL AND j.log_reads < %(tries)s
ORDER BY r.created_at DESC, j.job_id DESC
"""
READ_UNNAMED_AGAIN = """
UPDATE ci_jobs AS j SET log_read_at = NULL, log_reads = 0, log_failure = NULL
FROM ci_runs AS r
WHERE r.run_id = j.run_id AND r.created_at >= %(since)s AND j.outcome = 'failed' AND j.log_read_at IS NOT NULL
  AND NOT EXISTS (SELECT FROM ci_test_failures AS f WHERE f.job_id = j.job_id)
"""
# The logs that say how many tests a job ran, newest day first: for each job and finished day, those of its shards in the
# run that ci_test_counts would take, the newest in which it passed whole. A job whose last SILENT_READS logs named no
# total runs no test: it is asked again only SILENT_DAYS later, in case it has begun to.
COUNTED_LOGS_DUE = """
WITH whole AS (
  SELECT r.run_id, r.workflow_id, j.family, (r.created_at AT TIME ZONE 'UTC')::date AS day, r.created_at, r.stage,
    count(*) AS jobs
  FROM ci_runs AS r
  JOIN ci_jobs AS j ON j.run_id = r.run_id
  WHERE r.repository = %(repository)s AND r.created_at >= %(since)s AND r.created_at < %(until)s
    AND j.executed AND NOT j.carried AND NOT j.is_gate
  GROUP BY r.run_id, r.workflow_id, j.family
  HAVING bool_and(j.outcome IS NOT DISTINCT FROM 'passed')
), chosen AS (
  SELECT DISTINCT ON (workflow_id, family, day) workflow_id, family, day, run_id, jobs
  FROM whole
  ORDER BY workflow_id, family, day, ci_counting_order(stage), created_at DESC, run_id DESC
), asked AS (
  SELECT r.workflow_id, j.family, (r.created_at AT TIME ZONE 'UTC')::date AS day, max(j.tests_ran) AS ran,
    row_number() OVER (PARTITION BY r.workflow_id, j.family
                       ORDER BY (r.created_at AT TIME ZONE 'UTC')::date DESC) AS place
  FROM ci_runs AS r
  JOIN ci_jobs AS j ON j.run_id = r.run_id
  WHERE r.repository = %(repository)s AND j.outcome = 'passed' AND j.log_read_at IS NOT NULL
  GROUP BY r.workflow_id, j.family, (r.created_at AT TIME ZONE 'UTC')::date
), silent AS (
  SELECT workflow_id, family, max(day) AS last_asked
  FROM asked
  WHERE place <= %(silent_reads)s
  GROUP BY workflow_id, family
  HAVING count(*) = %(silent_reads)s AND max(ran) IS NULL
), ranked AS (
  SELECT c.*, sum(c.jobs) OVER (
      PARTITION BY c.day ORDER BY c.family ~* 'test|spec|e2e|check|unit' DESC, c.family, c.workflow_id
      ROWS UNBOUNDED PRECEDING
    ) - c.jobs AS before
  FROM chosen AS c
  LEFT JOIN silent AS s ON s.workflow_id = c.workflow_id AND s.family = c.family
  WHERE s.last_asked IS NULL OR c.day >= s.last_asked + %(silent_days)s
)
SELECT j.job_id
FROM ranked AS c
JOIN ci_jobs AS j ON j.run_id = c.run_id AND j.family = c.family
WHERE c.before < %(a_day)s
  AND j.executed AND NOT j.carried AND NOT j.is_gate AND j.log_read_at IS NULL AND j.log_reads < %(tries)s
ORDER BY c.day DESC, c.run_id DESC, j.job_id DESC
"""


def _row(item: Any, columns: Iterable[str]) -> dict[str, Any]:
    return {name: getattr(item, name) for name in columns}


class Store:
    """The collector's reads and writes, over one connection in autocommit."""

    def __init__(self, connection: psycopg.Connection):
        self.connection = connection

    def _many(self, statement: str, rows: list[dict[str, Any]]) -> None:
        if rows:
            with self.connection.transaction(), self.connection.cursor() as cursor:
                cursor.executemany(statement, rows)

    def apply_schema(self, schema: str, reader_role: str | None) -> bool:
        """Apply schema.sql unless this very text was applied last; whether it was."""
        from psycopg import sql

        # The reader is part of the version, so that naming another role grants it what it needs.
        version = hashlib.sha256(f"{reader_role}\n{schema}".encode()).hexdigest()
        with self.connection.transaction():
            if self.connection.execute("SELECT to_regclass('ci_state')").fetchone()[0] is not None:
                if self.get("", "schema") == version:
                    return False
            self.connection.execute(schema)
            if reader_role:
                role = sql.Identifier(reader_role)
                names = self.connection.execute(
                    "SELECT c.oid::regclass::text FROM pg_class AS c "
                    "WHERE c.relnamespace = current_schema()::regnamespace "
                    "AND c.relkind IN ('r', 'v') AND c.relname LIKE 'ci\\_%'").fetchall()
                self.connection.execute(sql.SQL("GRANT USAGE ON SCHEMA {} TO {}").format(
                    sql.Identifier(self.connection.execute("SELECT current_schema()").fetchone()[0]), role))
                for (name,) in names:
                    self.connection.execute(sql.SQL("GRANT SELECT ON {} TO {}").format(sql.SQL(name), role))
            self.set("", "schema", version)
        return True

    # The collector's own notes.

    def get(self, repository: str, key: str) -> str | None:
        row = self.connection.execute("SELECT value FROM ci_state WHERE repository = %s AND key = %s",
                                      (repository, key)).fetchone()
        return row[0] if row else None

    def set(self, repository: str, key: str, value: str | None) -> None:
        if value is None:
            self.connection.execute("DELETE FROM ci_state WHERE repository = %s AND key = %s", (repository, key))
            return
        self.connection.execute(
            "INSERT INTO ci_state (repository, key, value, updated_at) VALUES (%s, %s, %s, clock_timestamp()) "
            "ON CONFLICT (repository, key) DO UPDATE SET value = EXCLUDED.value, updated_at = EXCLUDED.updated_at",
            (repository, key, value))

    def get_time(self, repository: str, key: str) -> datetime | None:
        value = self.get(repository, key)
        return parse_time(value) if value else None

    def get_day(self, repository: str, key: str) -> date | None:
        value = self.get(repository, key)
        return date.fromisoformat(value) if value else None

    # What GitHub lists.

    def write_workflows(self, repository: str, items: Iterable[Any]) -> None:
        try:
            rows = [{"repository": repository, "workflow_id": _int(item["id"]), "name": _text(item["name"]) or "",
                     "path": str(item["path"]), "state": str(item["state"])} for item in items]
        except READING as error:
            raise ShapeError(f"a workflow has an unexpected shape: {error!r}") from None
        self._many(UPSERT_WORKFLOW, rows)

    def write_pull_requests(self, rows: list[dict[str, Any]]) -> int:
        self._many(UPSERT_PULL, rows)
        return len(rows)

    def write_runs(self, runs: Iterable[Run], now: datetime) -> int:
        """Write each run that is new or has changed since it was stored; how many."""
        newest: dict[int, Run] = {}
        for run in runs:
            known = newest.get(run.run_id)
            if known is None or (run.run_attempt, run.updated_at) > (known.run_attempt, known.updated_at):
                newest[run.run_id] = run
        stored = {row[0]: row[1:] for row in self.connection.execute(
            "SELECT run_id, run_attempt, status, updated_at FROM ci_runs WHERE run_id = ANY(%s)",
            (list(newest),)).fetchall()}
        rows = []
        for run in newest.values():
            if stored.get(run.run_id) != (run.run_attempt, run.status, run.updated_at):
                outcome, stale = run_outcome(run, None, now)
                rows.append(_row(run, RUN_COLUMNS) | {"outcome": outcome, "github_status_stale": stale})
        self._many(UPSERT_RUN, rows)
        return len(rows)

    def write_count(self, repository: str, day: date, runs: int, now: datetime) -> None:
        self.connection.execute(
            "INSERT INTO ci_github_run_counts (repository, day, runs, checked_at) VALUES (%s, %s, %s, %s) "
            "ON CONFLICT (repository, day) DO UPDATE SET runs = EXCLUDED.runs, checked_at = EXCLUDED.checked_at",
            (repository, day, runs, now))

    # Runs and their jobs.

    def _runs(self, where: str, *parameters: Any) -> list[Run]:
        rows = self.connection.execute(f"SELECT {', '.join(RUN_COLUMNS)} FROM ci_runs WHERE {where}",  # noqa: S608
                                       parameters).fetchall()
        return [Run(*row) for row in rows]

    def runs_due(self, repository: str, since: datetime, limit: int) -> list[Run]:
        """Finished runs whose jobs were not read since GitHub last changed them, newest first."""
        return self._runs(f"{RUNS_DUE} ORDER BY created_at DESC, run_id DESC LIMIT %s", repository, since, limit)

    def count_runs_due(self, repository: str) -> int:
        return self.connection.execute(f"SELECT count(*) FROM ci_runs WHERE {RUNS_DUE}",  # noqa: S608
                                       (repository, EVER)).fetchone()[0]

    def unfinished_runs(self, repository: str, now: datetime) -> list[Run]:
        return self._runs("repository = %s AND status <> 'completed' AND created_at < %s ORDER BY created_at",
                          repository, now - STUCK_AFTER)

    def write_history(self, history: History) -> None:
        run = history.run
        jobs = [_row(job, JOB_COLUMNS) for job in history.jobs]
        steps = [_row(step, STEP_COLUMNS[1:]) | {"job_id": job.job_id}
                 for job in history.jobs if job.ran for step in job.steps]
        with self.connection.transaction(), self.connection.cursor() as cursor:
            for statement, rows in (
                (UPSERT_ATTEMPT, [_row(attempt, Attempt.__dataclass_fields__) for attempt in history.attempts]),
                (UPSERT_JOB, jobs),
                (UPSERT_STEP, steps),
            ):
                if rows:
                    cursor.executemany(statement, rows)
            cursor.execute("UPDATE ci_runs SET outcome = %s, github_status_stale = %s, jobs_as_of = %s, "
                           "jobs_failure = NULL WHERE run_id = %s",
                           (history.outcome, history.github_status_stale, run.updated_at, run.run_id))

    def write_jobs_failure(self, run: Run, why: str, *, gone: bool) -> None:
        """Why a run's jobs could not be read; `gone` runs are not tried again until GitHub changes them."""
        self.connection.execute(
            "UPDATE ci_runs SET jobs_failure = %s, jobs_as_of = CASE WHEN %s THEN updated_at ELSE jobs_as_of END "
            "WHERE run_id = %s", (why[:500], gone, run.run_id))

    # Jobs' logs.

    def failed_logs_due(self, repository: str, since: datetime) -> list[int]:
        rows = self.connection.execute(FAILED_LOGS_DUE, {
            "repository": repository, "since": since, "tries": MAX_LOG_READS}).fetchall()
        return [row[0] for row in rows]

    def read_unnamed_again(self, reader: str, since: datetime) -> int:
        """Have the failed jobs' logs that named no test read again if another test_logs.py read them: this one may know
        their tool. How many."""
        version = hashlib.sha256(reader.encode()).hexdigest()
        with self.connection.transaction():
            if self.get("", "log_reader") == version:
                return 0
            self.set("", "log_reader", version)
            return self.connection.execute(READ_UNNAMED_AGAIN, {"since": since}).rowcount

    def counted_logs_due(self, repository: str, since: datetime, today: datetime) -> list[int]:
        rows = self.connection.execute(COUNTED_LOGS_DUE, {
            "repository": repository, "since": since, "until": today, "tries": MAX_LOG_READS,
            "silent_reads": SILENT_READS, "silent_days": SILENT_DAYS, "a_day": COUNTED_LOGS_A_DAY}).fetchall()
        return [row[0] for row in rows]

    def write_log(self, job_id: int, said: test_logs.LogTests, now: datetime) -> None:
        with self.connection.transaction(), self.connection.cursor() as cursor:
            cursor.execute("DELETE FROM ci_test_failures WHERE job_id = %s", (job_id,))
            if said.failures:
                cursor.executemany(
                    "INSERT INTO ci_test_failures (job_id, test_id, kind, message) VALUES (%s, %s, %s, %s)",
                    [(job_id, failure.test_id, failure.kind, failure.message) for failure in said.failures])
            cursor.execute("UPDATE ci_jobs SET log_read_at = %s, log_reads = log_reads + 1, log_failure = NULL, "
                           "tests_ran = %s, tests_skipped = %s WHERE job_id = %s", (now, said.ran, said.skipped, job_id))

    def write_log_failure(self, job_id: int, why: str, *, gone: bool) -> None:
        """Why a job's log could not be read; a log that is `gone` is not tried again."""
        self.connection.execute(
            "UPDATE ci_jobs SET log_failure = %s, log_reads = CASE WHEN %s THEN %s ELSE log_reads + 1 END "
            "WHERE job_id = %s", (why[:500], gone, MAX_LOG_READS, job_id))

    def prune_steps(self, repository: str, before: datetime) -> int:
        with self.connection.cursor() as cursor:
            cursor.execute("DELETE FROM ci_steps AS s USING ci_jobs AS j, ci_runs AS r WHERE s.job_id = j.job_id "
                           "AND r.run_id = j.run_id AND r.repository = %s AND r.created_at < %s", (repository, before))
            return cursor.rowcount


# --- one pass over the repositories -------------------------------------------------------------


@dataclass
class Report:
    runs: int = 0
    read: int = 0
    unreadable: int = 0
    pull_requests: int = 0
    logs: int = 0
    tests_failed: int = 0
    days: list[str] = field(default_factory=list)
    swept: bool = False
    left: int = 0
    behind: bool = False

    def __str__(self) -> str:
        said = [f"{self.runs} runs new or changed", f"{self.read} read in full",
                f"{self.pull_requests} pull requests"]
        if self.unreadable:
            said.append(f"{self.unreadable} could not be read")
        if self.logs:
            said.append(f"{self.logs} logs read, {self.tests_failed} failed tests named")
        if self.days:
            said.append(f"went back to {self.days[-1]}")
        if self.swept:
            said.append("finished the daily re-check")
        if self.behind:
            said.append(f"more to do ({self.left} runs still to read)")
        return ", ".join(said)


@dataclass
class Pass:
    """One repository's part of a cycle: what it found, and how far its daily re-check and its past have come."""

    repository: str
    now: datetime
    default_branch: str
    first_day: date
    oldest_sweep: date
    sweep: date | None
    back: date
    logs: bool
    calls: int
    report: Report = field(default_factory=Report)
    # What GitHub did not answer for: left for the next cycle.
    failed_runs: set[int] = field(default_factory=set)
    failed_logs: set[int] = field(default_factory=set)
    failure: CollectorError | None = None

    def since(self, days: int | None) -> datetime:
        """Where a window of the last so many days begins."""
        return self.now - timedelta(days=days) if days else EVER


class Collector:
    def __init__(self, settings: Settings, github: GitHub, store: Store, stop: threading.Event,
                 clock: Callable[[], datetime] = utc_now, monotonic: Callable[[], float] = time.monotonic):
        self.settings = settings
        self.github = github
        self.store = store
        self.stop = stop
        self._clock = clock
        self._monotonic = monotonic
        self._deadline = 0.0

    def low_on_calls(self) -> bool:
        """Whether the token's hourly allowance is down to what the settings leave for others."""
        remaining, resets_at = self.github.remaining, self.github.resets_at
        if remaining is None or (resets_at is not None and resets_at <= self._clock().timestamp()):
            return False
        return remaining < self.settings.rate_floor

    def collect(self, repositories: Sequence[str]) -> list[Pass]:
        """One pass over each repository (the module's docstring says what it does). One that fails holds only itself,
        and carries why."""
        passes: list[Pass] = []
        for repository in repositories:
            if self.stop.is_set() or (passes and isinstance(passes[-1].failure, RateLimited)):
                break
            passes.append(self._begin(repository))
        self._deadline = self._monotonic() + MAX_READ_SECONDS
        for days in WINDOWS:
            # A batch of each in turn, so that a busy repository does not hold up the others.
            waiting = [each for each in passes if each.failure is None]
            while waiting:
                waiting = [each for each in waiting if self._read_batch(each, days)]
        for each in passes:
            if each.failure is None:
                self._finish(each)
        return passes

    def _spent(self, current: Pass, since: int | None = None) -> bool:
        """Whether a repository's part of the cycle is over. `since` is the count of calls when its batch began."""
        calls = current.calls + (self.github.calls - since if since is not None else 0)
        return (self.stop.is_set() or calls >= self.settings.max_calls
                or self._monotonic() >= self._deadline or self.low_on_calls())

    def _begin(self, repository: str) -> Pass:
        """What GitHub lists of a repository as new since the last pass."""
        now, before = self._clock(), self.github.calls
        first_day = self.settings.first_day(now)
        refused_at = self.store.get_time(repository, "logs_refused_at")
        current = Pass(
            repository, now, default_branch="", first_day=first_day,
            oldest_sweep=max(first_day, now.date() - timedelta(days=SWEEP_DAYS)),
            sweep=self.store.get_day(repository, "sweep_next"),
            back=self.store.get_day(repository, "back_next") or (now - LOOKBACK).date(),
            logs=self.settings.log_days > 0 and (refused_at is None or now - refused_at >= LOGS_REFUSED_FOR), calls=0)
        try:
            current.default_branch = self.github.default_branch(repository)
            self.store.write_workflows(repository, self.github.workflows(repository))
            start = datetime.combine(first_day, day_time(0), timezone.utc)
            listed_at = self.store.get_time(repository, "runs_listed_at")
            floor = min(now - LOOKBACK, listed_at - OVERLAP) if listed_at else now - LOOKBACK
            current.report.runs += self.store.write_runs(self._runs_since(current, max(floor, start)), now)
            self.store.set(repository, "runs_listed_at", format_time(now))

            listed_at = self.store.get_time(repository, "pulls_listed_at")
            pulls = self._pulls_since(repository, max(listed_at - OVERLAP, start) if listed_at else start)
            current.report.pull_requests = self.store.write_pull_requests(pulls)
            self.store.set(repository, "pulls_listed_at", format_time(now))
        except CollectorError as error:
            current.failure = error
        if current.sweep is None and self._sweep_due(repository, now):
            current.sweep = now.date() - timedelta(days=1)
        current.calls = self.github.calls - before
        return current

    def _read_batch(self, current: Pass, days: int | None) -> bool:
        """One batch of what the window still lacks of a repository; whether to come back for more."""
        if self._spent(current):
            return False
        before = self.github.calls
        try:
            return self._read_due(current, days)
        except CollectorError as error:
            current.failure = error
            if isinstance(error, RateLimited):
                self._deadline = self._monotonic()  # for every repository: they share the token
            return False
        finally:
            current.calls += self.github.calls - before

    def _read_due(self, current: Pass, days: int | None) -> bool:
        repository, now, report, since = current.repository, current.now, current.report, current.since(days)
        due = [run for run in self.store.runs_due(repository, since, JOBS_BATCH + len(current.failed_runs))
               if run.run_id not in current.failed_runs][:JOBS_BATCH]
        if due:
            self._read_runs(due, current)
            return True
        logs = self._logs_due(current, since) if current.logs else []
        if logs:
            self._read_logs(logs, current)
            return True
        first_day = max(current.first_day, since.date())
        sweep, back = current.sweep, current.back
        if sweep is not None and sweep >= max(current.oldest_sweep, first_day):
            total, written = self._list_day(current, sweep)
            report.runs += written
            self.store.write_count(repository, sweep, total, now)
            if sweep == back:
                self._went_back(current)
            current.sweep = sweep - timedelta(days=1)
            self.store.set(repository, "sweep_next", current.sweep.isoformat())
            return True
        if sweep is not None:
            if sweep >= current.oldest_sweep:
                return False  # the next window goes on with it
            for run in self.store.unfinished_runs(repository, now):
                self._read_run(run, now, report)
            self.store.prune_steps(repository, now - self.settings.keep_steps)
            self.store.set(repository, "swept_at", format_time(now))
            self.store.set(repository, "sweep_next", None)
            current.sweep, report.swept = None, True
            return True
        if back >= first_day:
            report.runs += self._list_day(current, back)[1]
            self._went_back(current)
            return True
        return False

    def _went_back(self, current: Pass) -> None:
        current.report.days.append(current.back.isoformat())
        current.back -= timedelta(days=1)
        self.store.set(current.repository, "back_next", current.back.isoformat())

    def _finish(self, current: Pass) -> None:
        repository, report = current.repository, current.report
        report.left = max(0, self.store.count_runs_due(repository) - len(current.failed_runs))
        report.behind = (report.left > 0 or current.sweep is not None or current.back >= current.first_day
                         or (current.logs and bool(self._logs_due(current, EVER))))
        self.store.set(repository, "last_success_at", format_time(self._clock()))

    # Listing.

    def _parse(self, current: Pass, items: Iterable[Any]) -> list[Run]:
        return [run_from_api(current.repository, item, current.default_branch, self.settings.rules) for item in items]

    def _runs_since(self, current: Pass, floor: datetime) -> list[Run]:
        found: list[Run] = []
        for page in range(1, MAX_LISTING_PAGES + 1):
            items, total = self.github.runs(current.repository, page)
            listed = self._parse(current, items)
            found.extend(run for run in listed if run.created_at >= floor)
            if not listed or listed[-1].created_at < floor or page * PER_PAGE >= total:
                break
        return found

    def _runs_created(self, current: Pass, created: str) -> tuple[list[Run], int]:
        items, total = self.github.runs(current.repository, 1, created)
        found = self._parse(current, items)
        for page in range(2, -(-min(total, FILTERED_LISTING_CAP) // PER_PAGE) + 1):
            found.extend(self._parse(current, self.github.runs(current.repository, page, created)[0]))
        return found, total

    def _list_day(self, current: Pass, day: date) -> tuple[int, int]:
        """List one UTC day whole; GitHub's count of its runs, and how many were written."""
        runs, total = self._runs_created(current, day.isoformat())
        if total > FILTERED_LISTING_CAP:
            runs, total = [], 0
            for hour in range(24):
                listed, counted = self._runs_created(current, f"{day}T{hour:02d}:00:00Z..{day}T{hour:02d}:59:59Z")
                runs.extend(listed)
                total += counted
        return total, self.store.write_runs(runs, current.now)

    def _pulls_since(self, repository: str, floor: datetime) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for page in range(1, MAX_PULL_PAGES + 1):
            listed = [pull_request_from_api(repository, item, self.settings.rules)
                      for item in self.github.pulls(repository, page)]
            found.extend(pull for pull in listed if pull["updated_at"] >= floor)
            if len(listed) < PER_PAGE or listed[-1]["updated_at"] < floor:
                break
        return found

    def _sweep_due(self, repository: str, now: datetime) -> bool:
        today = datetime.combine(now.date(), SWEEP_AFTER, timezone.utc)
        swept_at = self.store.get_time(repository, "swept_at")
        # The first re-check follows the first copy at once: it is what counts GitHub's runs for each day.
        return swept_at is None or (now >= today and swept_at < today)

    # Jobs.

    def _read_run(self, run: Run, now: datetime, report: Report) -> bool:
        """Read one run's jobs and write its history; False when GitHub failed and the run stays due."""
        try:
            jobs = [job_from_api(item, self.settings.rules) for item in self.github.jobs(run.repository, run.run_id)]
            history = history_of(run, jobs, now)
        except (RateLimited, Refused):
            raise
        except (Missing, ShapeError) as error:
            self.store.write_jobs_failure(run, str(error), gone=True)
            report.unreadable += 1
            return True
        except GitHubError as error:
            self.store.write_jobs_failure(run, str(error), gone=False)
            report.unreadable += 1
            return False
        self.store.write_history(history)
        report.read += 1
        return True

    def _read_runs(self, due: Iterable[Run], current: Pass) -> None:
        in_a_row, began = 0, self.github.calls
        for run in due:
            if self._spent(current, began):
                return
            if self._read_run(run, current.now, current.report):
                in_a_row = 0
                continue
            current.failed_runs.add(run.run_id)
            in_a_row += 1
            if in_a_row >= MAX_FAILURES_IN_A_ROW:
                raise GitHubError(f"the jobs of {in_a_row} runs in a row could not be read; the last is {run.html_url}")

    # Jobs' logs.

    def _logs_due(self, current: Pass, since: datetime) -> list[int]:
        today = datetime.combine(current.now.date(), day_time(0), timezone.utc)
        since = max(since, today - timedelta(days=self.settings.log_days))
        # A day is counted by its best run, so only once the window holds the whole of it.
        whole_days = datetime.combine((since + timedelta(days=1, microseconds=-1)).date(), day_time(0), timezone.utc)
        for due in (self.store.failed_logs_due(current.repository, since),
                    self.store.counted_logs_due(current.repository, whole_days, today)):
            left = [job_id for job_id in due if job_id not in current.failed_logs]
            if left:
                return left[:LOGS_BATCH]
        return []

    def _read_logs(self, due: Iterable[int], current: Pass) -> None:
        """Read what each job's log says of its tests. Logs are an extra: none that cannot be read fails the pass."""
        in_a_row, began = 0, self.github.calls
        for job_id in due:
            if self._spent(current, began):
                return
            try:
                text = self.github.log_tail(current.repository, job_id).decode("utf-8", errors="replace")
            except RateLimited:
                raise
            except Refused as error:
                log(f"{current.repository}: the token may not read jobs' logs, so no test is named or counted: {error}")
                self.store.set(current.repository, "logs_refused", log.clean(error)[:500])
                self.store.set(current.repository, "logs_refused_at", format_time(current.now))
                current.logs = False
                return
            except GitHubError as error:
                self.store.write_log_failure(job_id, str(error), gone=isinstance(error, Missing))
                current.failed_logs.add(job_id)
                in_a_row = 0 if isinstance(error, Missing) else in_a_row + 1
                if in_a_row >= MAX_FAILURES_IN_A_ROW:
                    current.logs = False  # until the next pass
                    return
                continue
            in_a_row = 0
            said = test_logs.read(text)
            self.store.write_log(job_id, said, current.now)
            current.report.logs += 1
            current.report.tests_failed += len(said.failures)
            if self.store.get(current.repository, "logs_refused"):
                self.store.set(current.repository, "logs_refused", None)
                self.store.set(current.repository, "logs_refused_at", None)


# --- running it ---------------------------------------------------------------------------------


def cycle(collector: Collector) -> tuple[bool, float]:
    """A pass over every repository; whether work is left, and the seconds to wait before the next."""
    settings, behind, limited = collector.settings, False, 0.0
    for each in collector.collect(settings.repositories):
        if each.failure is None:
            log(f"{each.repository}: {each.report}")
            behind = behind or each.report.behind
            continue
        log(f"{each.repository}: {each.failure}")
        collector.store.set(each.repository, "last_failure", log.clean(each.failure)[:500])
        if isinstance(each.failure, RateLimited):
            limited = max(limited, each.failure.wait)
    if limited:
        return True, limited
    if collector.low_on_calls() and collector.github.resets_at:
        # What is left of the hour's calls is for the token's other users: wait for the next hour.
        until_reset = min(max(collector.github.resets_at - time.time() + 5, settings.interval), 3_600.0)
        log(f"the token has {collector.github.remaining} calls left this hour; waiting {until_reset / 60:.0f} minutes")
        return behind, until_reset
    return behind, BEHIND_DELAY if behind else settings.interval


def connect(settings: Settings) -> psycopg.Connection:
    import psycopg

    connection = psycopg.connect(settings.database_url, autocommit=True, connect_timeout=10,
                                 application_name=USER_AGENT)
    connection.execute("SET timezone TO 'UTC'")
    return connection


def wait_for_turn(connection: psycopg.Connection, stop: threading.Event) -> None:
    """Return once this process alone writes to the database: a new release can start before the old one stops."""
    while not connection.execute("SELECT pg_try_advisory_lock(hashtext('ci_collector'))").fetchone()[0]:
        log("another collector is writing to this database; waiting for it to stop")
        if stop.wait(DATABASE_RETRY_DELAY):
            return


def run(settings: Settings, stop: threading.Event, *, once: bool) -> int:
    import psycopg

    github = GitHub(settings.token, settings.api_url)
    while not stop.is_set():
        try:
            with connect(settings) as connection:
                wait_for_turn(connection, stop)
                store = Store(connection)
                if not stop.is_set() and store.apply_schema(SCHEMA.read_text(encoding="utf-8"), settings.reader_role):
                    log("applied schema.sql")
                if not stop.is_set() and settings.log_days:
                    since = datetime.now(timezone.utc) - timedelta(days=settings.log_days)
                    again = store.read_unnamed_again(Path(test_logs.__file__).read_text(encoding="utf-8"), since)
                    if again:
                        log(f"test_logs.py changed: reading {again} failed jobs' logs that named no test again")
                collector = Collector(settings, github, store, stop)
                while not stop.is_set():
                    behind, wait = cycle(collector)
                    if once and not behind:
                        return 1 if any(_failed(store, name) for name in settings.repositories) else 0
                    stop.wait(wait)
        except psycopg.OperationalError as error:
            log(f"the database did not answer: {error}")
            if once:
                return 1
            stop.wait(DATABASE_RETRY_DELAY)
        except psycopg.Error as error:
            # Not a traceback: psycopg can quote a malformed DATABASE_URL, password and all.
            log(f"the database refused: {error}")
            return 1
    return 0


def _failed(store: Store, repository: str) -> bool:
    return store.connection.execute(
        "SELECT EXISTS (SELECT 1 FROM ci_data_quality WHERE repository = %s AND check_name = 'collector_failure')",
        (repository,)).fetchone()[0]


def check(settings: Settings) -> int:
    """Try every permission the collector needs; how many problems there are."""
    import psycopg

    problems = 0
    github = GitHub(settings.token, settings.api_url)
    for repository in settings.repositories:
        for what, needs, read in (
            ("the repository", "access to it", lambda name=repository: github.default_branch(name)),
            ("its workflow runs", "Actions: read", lambda name=repository: github.runs(name, 1)),
            ("its pull requests", "Pull requests: read", lambda name=repository: github.pulls(name, 1)),
        ):
            try:
                read()
            except CollectorError as error:
                problems += 1
                log(f"{repository}: cannot read {what}; the token needs {needs} ({error})")
                break
        else:
            log(f"{repository}: the token can read it")
    if github.remaining is not None:
        log(f"the token has {github.remaining} calls left this hour")
        if github.remaining < settings.rate_floor:
            problems += 1
            log(f"that is under CI_RATE_FLOOR ({settings.rate_floor}), so the collector would wait")
    try:
        with connect(settings) as connection:
            may_create, schema = connection.execute(
                "SELECT has_schema_privilege(current_schema(), 'CREATE'), current_schema()").fetchone()
            if may_create:
                log(f"the database answers, and tables can be made in the schema {schema}")
            else:
                problems += 1
                log(f"the database answers, but its user may not make tables in the schema {schema}")
            if settings.reader_role and not connection.execute(
                    "SELECT 1 FROM pg_roles WHERE rolname = %s", (settings.reader_role,)).fetchone():
                problems += 1
                log(f"CI_READER_ROLE: the database has no role {settings.reader_role}")
    except psycopg.Error as error:
        problems += 1
        log(f"the database did not answer: {error}")
    log("everything the collector needs is there" if not problems else f"{problems} to fix")
    return 1 if problems else 0


def main(arguments: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0],
                                     epilog="The settings are environment variables; see the top of this file.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="stop once nothing is left to read")
    mode.add_argument("--check", action="store_true", help="test the token and the database, and write nothing")
    options = parser.parse_args(arguments)
    try:
        settings = Settings.from_environment(os.environ)
    except SettingsError as error:
        log(error)
        return 2
    log.hide(settings)
    if options.check:
        return check(settings)
    stop = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stop.set())
    log(f"collecting {', '.join(settings.repositories)}")
    return run(settings, stop, once=options.once)


if __name__ == "__main__":
    sys.exit(main())
