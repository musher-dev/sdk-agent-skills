#!/usr/bin/env python3
"""Where a pull request's CI time went: collect a head commit's runs, jobs and steps and report them.

Part of the ci-timing Agent Skill (https://github.com/musher-dev/sdk-agent-skills,
MIT). Copy it into your repository, such as at .github/ci-timing/ci_timing.py,
and run it from a job that runs after the others (assets/ci-timing-job.yml).

It needs Python 3.11 or later and nothing outside the standard library. It
reads GitHub's REST API with the token in GH_TOKEN or GITHUB_TOKEN, and only
reads: every workflow run of the head commit, each run's jobs and their steps,
and, for the whole pull request's total, the earlier runs of its head branch.
It sends nothing anywhere else. It writes three files:

  ci-timing.json  the record: every run, job and step, each step's phase, each
                  run's critical path. Run, job and commit fields use
                  OpenTelemetry's CI/CD and VCS attribute names.
  ci-timing.html  one self-contained page: inline CSS and SVG, no script, no
                  external file, so it reads as an artifact opened in a browser
  comment.md      the sticky pull request comment, opening with
                  ``<!-- ci-timing-report -->``; replace
                  ``__CI_TIMING_PAGE_URL__`` with the page's address
                  (sticky_comment.py does)

What GitHub's answers make awkward, and how this handles it:

- A run that a script cancels when a job fails (``gh run cancel`` from a
  failing step, say) leaves that job ``cancelled`` too: a job cancelled with a
  failed step failed, and is the run's culprit.
- Re-running some of a run's jobs lists the others again in the new attempt
  with a new ``created_at`` and the times they ran with before. Such a copy
  started before it was created; it is kept from an earlier attempt, never
  waits for a machine and adds no machine time.
- A skipped step took no time and counts towards no phase.
- Timestamps are whole seconds, so a step may start before the last one
  ended. Overlapping steps count only the time no earlier step of the job
  covered.
- A job its ``if:`` skipped has no steps and no runner: a planned skip.
- A short job that starts once at least two others have finished and does no
  work (an aggregate "required" job) is a gate, and never a culprit.
- This report's own job is still running while it collects; an unfinished
  job is left out and the run's wall ends at its last finished job.
- A call GitHub refuses (a 502, say) is not retried: the report is written
  without it, and its data quality section names the gap.

A step's phase is that of the longest verb its name starts with in the step
verb dictionary (``--phases``, step-verbs.json beside this file):
``{phases: [{phase, description}], verbs: {verb: phase}, rejected: [...]}``.
A verb matches when it is the whole name or a space or comma follows it, so
"Check out the repository" is setup although "Check" is check. GitHub's own
steps (``Set up job``, ``Complete job``, ``Post …``) are the phase ``runner``;
a step GitHub named after the action it uses (``Run actions/checkout@<sha>``)
or a verb the dictionary lacks is ``unclassified``, and the data quality
section lists them.

Usage:
    python3 ci_timing.py --repo OWNER/NAME --sha <head sha> [--pr N] [--workflow NAME] \
        --phases step-verbs.json --out DIR [--self-job NAME] [--from-fixture F | --record F]
"""

from __future__ import annotations

import argparse
import gzip
import html
import http.client
import json
import os
import re
import sys
import urllib.parse
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Container, Iterable, Mapping, Sequence

SCHEMA_VERSION: Final = 1
JSON_FILE: Final = "ci-timing.json"
HTML_FILE: Final = "ci-timing.html"
COMMENT_FILE: Final = "comment.md"
COMMENT_MARKER: Final = "<!-- ci-timing-report -->"
PAGE_URL_PLACEHOLDER: Final = "__CI_TIMING_PAGE_URL__"
PER_PAGE: Final = 100
# A listing longer than this many pages is cut short and the cut is recorded: 2,000 runs of one
# branch, or 2,000 jobs of one run, is far past anything this repository has had.
MAX_PAGES: Final = 20
TIMEOUT_SECONDS: Final = 30
# Timestamps are whole seconds: a job created at 12:00:01 may follow one that completed at 12:00:02.
TOLERANCE_SECONDS: Final = 1
# A gate job ran at most this long, after at least this many other jobs.
GATE_MAX_SECONDS: Final = 60
GATE_MIN_FANIN: Final = 2
SLOWEST_STEPS: Final = 15
RUNNER_PHASE: Final = "runner"
UNCLASSIFIED: Final = "unclassified"
FAILED_CONCLUSIONS: Final = frozenset({"failure", "timed_out", "startup_failure"})
# The step names GitHub writes itself: no workflow can rename them.
RUNNER_STEP: Final = re.compile(r"^(Set up job|Complete job|Post .+)$")
# GitHub names an unnamed `uses:` step after the action: `Run actions/checkout@<sha>`, `Run ./.github/actions/x`.
GENERATED_STEP: Final = re.compile(r"^Run (?:[\w.-]+/[\w./-]+@\S+|\./\S+|docker://\S+)$")
# OpenTelemetry's cicd.pipeline.result and cicd.pipeline.task.run.result values.
OTEL_RESULT: Final = {
    "passed": "success",
    "failed": "failure",
    "cancelled": "cancellation",
    "superseded": "cancellation",
    "skipped": "skip",
}
OTEL_TASK_RESULT: Final = {
    "success": "success",
    "failure": "failure",
    "timed_out": "timeout",
    "startup_failure": "error",
    "cancelled": "cancellation",
    "skipped": "skip",
}


class CiTimingError(Exception):
    """The report cannot be made at all: a bad argument or an unreadable dictionary or fixture."""


@dataclass(frozen=True, slots=True)
class Gap:
    """A call that got no usable answer, so the report is missing what it would have said."""

    path: str
    status: int | None
    reason: str


class Source:
    """Answers ``GET <path>`` with the decoded body, or None after recording a gap."""

    def __init__(self) -> None:
        self.gaps: list[Gap] = []

    def get(self, path: str) -> object | None:
        raise NotImplementedError


class GitHub(Source):
    """GitHub's REST API, read-only, one attempt per call: the report notes a gap instead of retrying."""

    def __init__(self, token: str, api_url: str = "https://api.github.com") -> None:
        super().__init__()
        parsed = urllib.parse.urlsplit(api_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise CiTimingError(f"{api_url!r} is not an https:// API address")
        self._token = token
        self._host = parsed.hostname
        self._port = parsed.port
        self._prefix = parsed.path.rstrip("/")

    def get(self, path: str) -> object | None:
        connection = http.client.HTTPSConnection(self._host, self._port, timeout=TIMEOUT_SECONDS)
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self._token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "ci-timing-report",
        }
        try:
            connection.request("GET", self._prefix + path, headers=headers)
            response = connection.getresponse()
            body = response.read()
            if response.status != HTTPStatus.OK:
                self.gaps.append(Gap(path, response.status, response.reason or "HTTP error"))
                return None
            return json.loads(body.decode("utf-8"))
        except (http.client.HTTPException, TimeoutError, OSError, ValueError) as error:
            self.gaps.append(Gap(path, None, str(error)[:200]))
        finally:
            connection.close()
        return None


class Fixture(Source):
    """Recorded answers: ``{path: {"status": 200, "body": …}}``; a missing path is a gap like any refusal."""

    def __init__(self, answers: Mapping[str, Mapping[str, object]]) -> None:
        super().__init__()
        self._answers = answers

    @classmethod
    def load(cls, path: Path) -> Fixture:
        try:
            raw = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
            answers = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError) as error:
            raise CiTimingError(f"cannot read the fixture {path}: {error}") from None
        if not isinstance(answers, dict):
            raise CiTimingError(f"{path} is not an object of recorded answers")
        return cls(answers)

    def get(self, path: str) -> object | None:
        answer = self._answers.get(path)
        if answer is None:
            self.gaps.append(Gap(path, None, "not in the fixture"))
            return None
        status = int(str(answer.get("status", 200)))
        if status != HTTPStatus.OK:
            self.gaps.append(Gap(path, status, str(answer.get("reason", "recorded refusal"))))
            return None
        return answer.get("body")


class Recorder(Source):
    """Passes each call to another source and keeps its answer, pruned to the fields this module reads."""

    def __init__(self, inner: Source) -> None:
        super().__init__()
        self._inner = inner
        self.answers: dict[str, dict[str, object]] = {}

    def get(self, path: str) -> object | None:
        before = len(self._inner.gaps)
        body = self._inner.get(path)
        for gap in self._inner.gaps[before:]:
            self.gaps.append(gap)
            self.answers[path] = {"status": gap.status or 0, "reason": gap.reason}
        if body is not None:
            self.answers[path] = {"status": 200, "body": prune(body)}
        return body

    def write(self, path: Path) -> None:
        text = json.dumps(self.answers, indent=None, sort_keys=True, separators=(",", ":"))
        data = text.encode("utf-8")
        path.write_bytes(gzip.compress(data, mtime=0) if path.suffix == ".gz" else data)


_RUN_FIELDS: Final = (
    "id", "name", "head_branch", "head_sha", "event", "status", "conclusion", "run_attempt",
    "run_started_at", "created_at", "updated_at", "html_url",
)  # fmt: skip
_JOB_FIELDS: Final = (
    "id", "run_id", "run_attempt", "name", "status", "conclusion", "created_at", "started_at",
    "completed_at", "html_url", "runner_name",
)  # fmt: skip
_STEP_FIELDS: Final = ("name", "number", "status", "conclusion", "started_at", "completed_at")


def _pick(item: object, keys: Iterable[str]) -> dict[str, object]:
    source = item if isinstance(item, dict) else {}
    return {key: source.get(key) for key in keys if key in source}


def prune(body: object) -> object:
    """A recorded answer with only what this module reads: no actor, no repository, nothing private."""
    if not isinstance(body, dict):
        return body
    if "workflow_runs" in body:
        runs = [_pick(run, _RUN_FIELDS) for run in body.get("workflow_runs") or []]
        return {"total_count": body.get("total_count"), "workflow_runs": runs}
    if "jobs" in body:
        jobs = []
        for job in body.get("jobs") or []:
            kept = _pick(job, _JOB_FIELDS)
            kept["steps"] = [_pick(step, _STEP_FIELDS) for step in job.get("steps") or []]
            jobs.append(kept)
        return {"total_count": body.get("total_count"), "jobs": jobs}
    if "head" in body and "number" in body:
        head = body.get("head") or {}
        return {
            "number": body.get("number"),
            "html_url": body.get("html_url"),
            "head": _pick(head, ("ref", "sha")),
        }
    return body


def listing(source: Source, path: str, key: str) -> tuple[list[dict[str, object]], bool]:
    """Every item of a paginated listing, and whether it was read whole."""
    items: list[dict[str, object]] = []
    joiner = "&" if "?" in path else "?"
    for page in range(1, MAX_PAGES + 1):
        body = source.get(f"{path}{joiner}per_page={PER_PAGE}&page={page}")
        if not isinstance(body, dict):
            return items, False
        batch = [item for item in body.get(key) or [] if isinstance(item, dict)]
        items.extend(batch)
        total = body.get("total_count")
        if len(batch) < PER_PAGE or (isinstance(total, int) and len(items) >= total):
            return items, True
    source.gaps.append(Gap(path, None, f"cut after {MAX_PAGES} pages"))
    return items, False


def parse_time(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value).astimezone(UTC)


def seconds(start: datetime | None, end: datetime | None) -> int | None:
    """Whole seconds from start to end; never negative (GitHub's skipped jobs end before they start)."""
    if start is None or end is None:
        return None
    return max(0, round((end - start).total_seconds()))


def _iso(at: datetime | None) -> str | None:
    return None if at is None else at.strftime("%Y-%m-%dT%H:%M:%SZ")


def _text(value: object) -> str | None:
    return None if value is None else str(value)


def _step_verbs(data: object) -> object:
    """The dictionary itself, from a release's checks/data/index.json or as the bare object."""
    if isinstance(data, dict) and "conventions" in data:
        for key in ("conventions", "index", "step_verbs"):
            data = data.get(key) if isinstance(data, dict) else None
    return data


@dataclass(frozen=True, slots=True)
class Phases:
    """The step verb dictionary: each phase in a job's order, and each verb to its phase."""

    verbs: Mapping[str, str]
    order: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Phases:
        try:
            data = _step_verbs(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as error:
            raise CiTimingError(f"cannot read the verb dictionary {path}: {error}") from None
        shape = f"{path} is not the step verb dictionary ({{phases: [{{phase}}], verbs: {{verb: phase}}}})"
        if not isinstance(data, dict):
            raise CiTimingError(shape)
        phases, verbs = data.get("phases"), data.get("verbs")
        if not isinstance(phases, list) or not isinstance(verbs, dict):
            raise CiTimingError(shape)
        order = tuple(
            str(entry["phase"]) for entry in phases if isinstance(entry, dict) and "phase" in entry
        )
        if len(order) != len(phases) or not all(isinstance(v, str) for v in verbs.values()):
            raise CiTimingError(shape)
        unknown = sorted({phase for phase in verbs.values() if phase not in order})
        reserved = sorted({RUNNER_PHASE, UNCLASSIFIED} & set(order))
        if unknown or reserved:
            raise CiTimingError(
                f"{path}: verbs map to phases it does not list ({', '.join(unknown)})"
                if unknown
                else f"{path}: {', '.join(reserved)} is this report's own phase, not the dictionary's"
            )
        return cls({str(verb): phase for verb, phase in verbs.items()}, order)

    @property
    def names(self) -> list[str]:
        """The dictionary's phases, in the order a job runs them."""
        return list(self.order)

    def classify(self, name: str) -> tuple[str, str | None]:
        """A step name's phase and verb: the longest verb the name starts with.

        A verb matches when it is the whole name or a space or comma follows it, so
        "Check out the repository" is setup although "Check" is check. A name no verb
        matches is unclassified, with its first word as the verb the dictionary lacks.
        """
        if RUNNER_STEP.match(name):
            return RUNNER_PHASE, None
        if GENERATED_STEP.match(name):
            return UNCLASSIFIED, None
        matches = [
            verb
            for verb in self.verbs
            if name == verb or name.startswith((f"{verb} ", f"{verb},"))
        ]
        if matches:
            verb = max(matches, key=len)
            return self.verbs[verb], verb
        first = name.split(maxsplit=1)[0].rstrip(",") if name.strip() else ""
        return UNCLASSIFIED, first


@dataclass(frozen=True, slots=True)
class Step:
    name: str
    number: int
    status: str
    conclusion: str | None
    started_at: datetime | None
    completed_at: datetime | None
    phase: str = UNCLASSIFIED
    verb: str | None = None
    # The seconds no earlier step of its job covered: what it adds to its phase.
    counted_seconds: int = 0
    overlapped: bool = False

    @property
    def counts(self) -> bool:
        return self.status == "completed" and self.conclusion not in ("skipped", None)


@dataclass(frozen=True, slots=True)
class Job:
    job_id: int
    run_id: int
    attempt: int
    name: str
    status: str
    conclusion: str | None
    created_at: datetime | None
    started_at: datetime | None
    completed_at: datetime | None
    url: str
    runner: str | None
    steps: tuple[Step, ...]
    carried: bool = False
    gate: bool = False

    @property
    def executed(self) -> bool:
        """It ran on a runner (a planned skip has neither runner nor step)."""
        return bool(self.runner) or bool(self.steps)

    @property
    def finished(self) -> bool:
        return self.status == "completed" and self.completed_at is not None

    @property
    def failed_step(self) -> str | None:
        return next((step.name for step in self.steps if step.conclusion == "failure"), None)

    @property
    def outcome(self) -> str:
        """The job's outcome; a job cancelled with a failed step failed (it cancelled its own run)."""
        if self.status != "completed":
            return "in_progress"
        if self.conclusion == "success":
            return "passed"
        if self.conclusion in FAILED_CONCLUSIONS:
            return "failed"
        if self.conclusion == "cancelled":
            return "failed" if self.failed_step is not None else "cancelled"
        if self.conclusion == "skipped":
            return "skipped"
        return "neutral"

    @property
    def planned_skip(self) -> bool:
        return self.conclusion == "skipped" and not self.executed

    @property
    def counted(self) -> bool:
        """It ran in this attempt and finished: its time is this attempt's."""
        return self.executed and self.finished and not self.carried and self.started_at is not None

    @property
    def duration_seconds(self) -> int | None:
        return seconds(self.started_at, self.completed_at) if self.executed else None

    @property
    def queue_seconds(self) -> int | None:
        """Waiting for a machine: from its needs being met (``created_at``) to a runner taking it."""
        if not self.executed or self.carried:
            return None
        return seconds(self.created_at, self.started_at)


@dataclass(frozen=True, slots=True)
class Link:
    """One job of a run's critical path, and what it spent: waiting on the job before, queued, running."""

    job: Job
    wait_seconds: int
    queue_seconds: int
    duration_seconds: int


@dataclass(slots=True)
class Run:
    run_id: int
    workflow: str
    attempt: int
    event: str
    branch: str | None
    sha: str
    status: str
    conclusion: str | None
    started_at: datetime | None
    created_at: datetime | None
    updated_at: datetime | None
    url: str
    jobs: list[Job] = field(default_factory=list)
    jobs_complete: bool = True
    superseded: bool = False
    earlier_attempt_seconds: int = 0

    @property
    def finished_jobs(self) -> list[Job]:
        return [job for job in self.jobs if job.counted]

    @property
    def outcome(self) -> str:
        """The run's outcome, from the latest attempt's jobs where GitHub's conclusion hides it."""
        if self.status != "completed":
            return "in_progress"
        if self.conclusion == "success":
            return "passed"
        if self.conclusion in FAILED_CONCLUSIONS:
            return "failed"
        if self.conclusion == "cancelled":
            if any(job.outcome == "failed" for job in self.jobs if not job.gate):
                return "failed"
            return "superseded" if self.superseded else "cancelled"
        if self.conclusion == "skipped":
            return "skipped"
        return "neutral"

    @property
    def ended_at(self) -> datetime | None:
        """Its last update once it completed; while a job still runs (this report's own), its last finished job."""
        if self.status == "completed":
            return self.updated_at
        return max(
            (job.completed_at for job in self.finished_jobs if job.completed_at), default=None
        )

    @property
    def wall_seconds(self) -> int | None:
        return seconds(self.started_at, self.ended_at)

    @property
    def queue_seconds(self) -> int | None:
        """Waiting for a machine, for a run: its start to its first job's start."""
        first = min((job.started_at for job in self.finished_jobs if job.started_at), default=None)
        return seconds(self.started_at, first)

    @property
    def job_seconds(self) -> int:
        """Machine time: every job this attempt ran, a cancelled one until it stopped."""
        return sum(job.duration_seconds or 0 for job in self.finished_jobs)

    @property
    def job_queue_seconds(self) -> int:
        return sum(job.queue_seconds or 0 for job in self.finished_jobs)

    @property
    def culprits(self) -> list[Job]:
        return [job for job in self.jobs if job.outcome == "failed" and not job.gate]


def _step(item: Mapping[str, object], phases: Phases) -> Step:
    name = str(item.get("name") or "")
    phase, verb = phases.classify(name)
    return Step(
        name=name,
        number=int(str(item.get("number") or 0)),
        status=str(item.get("status") or ""),
        conclusion=_text(item.get("conclusion")),
        started_at=parse_time(item.get("started_at")),
        completed_at=parse_time(item.get("completed_at")),
        phase=phase,
        verb=verb,
    )


def count_steps(steps: Iterable[Step], job_start: datetime | None) -> tuple[Step, ...]:
    """Each step with the seconds no earlier step of its job covered: overlapping ranges count once."""
    ordered = sorted(
        steps, key=lambda step: (step.started_at or datetime.min.replace(tzinfo=UTC), step.number)
    )
    cursor = job_start
    counted: list[Step] = []
    for step in ordered:
        if not step.counts or step.started_at is None or step.completed_at is None:
            counted.append(step)
            continue
        start = step.started_at if cursor is None else max(step.started_at, cursor)
        overlapped = (
            cursor is not None and step.started_at < cursor and step.completed_at > step.started_at
        )
        counted.append(
            replace(
                step, counted_seconds=seconds(start, step.completed_at) or 0, overlapped=overlapped
            )
        )
        cursor = step.completed_at if cursor is None else max(cursor, step.completed_at)
    return tuple(sorted(counted, key=lambda step: step.number))


def job_from_api(item: Mapping[str, object], phases: Phases) -> Job:
    started = parse_time(item.get("started_at"))
    created = parse_time(item.get("created_at"))
    raw_steps = item.get("steps") or []
    steps = (
        [_step(step, phases) for step in raw_steps if isinstance(step, dict)]
        if isinstance(raw_steps, list)
        else []
    )
    runner = _text(item.get("runner_name"))
    return Job(
        job_id=int(str(item.get("id"))),
        run_id=int(str(item.get("run_id"))),
        attempt=int(str(item.get("run_attempt") or 1)),
        name=str(item.get("name") or ""),
        status=str(item.get("status") or ""),
        conclusion=_text(item.get("conclusion")),
        created_at=created,
        started_at=started,
        completed_at=parse_time(item.get("completed_at")),
        url=str(item.get("html_url") or ""),
        runner=runner or None,
        steps=count_steps(steps, started),
        # A copy of an earlier attempt's job keeps the times it ran with, so it started before it was created.
        carried=started is not None and created is not None and started < created,
    )


def run_from_api(item: Mapping[str, object]) -> Run:
    return Run(
        run_id=int(str(item.get("id"))),
        workflow=str(item.get("name") or ""),
        attempt=int(str(item.get("run_attempt") or 1)),
        event=str(item.get("event") or ""),
        branch=_text(item.get("head_branch")),
        sha=str(item.get("head_sha") or ""),
        status=str(item.get("status") or ""),
        conclusion=_text(item.get("conclusion")),
        started_at=parse_time(item.get("run_started_at")) or parse_time(item.get("created_at")),
        created_at=parse_time(item.get("created_at")),
        updated_at=parse_time(item.get("updated_at")),
        url=str(item.get("html_url") or ""),
    )


def mark_gates(jobs: Sequence[Job]) -> list[Job]:
    """Gate jobs: short, and started once at least two jobs that began before them had all finished."""
    done = [job for job in jobs if job.executed and job.finished and job.started_at is not None]
    gates: set[int] = set()
    for job in done:
        if job.carried or (job.duration_seconds or 0) > GATE_MAX_SECONDS or job.started_at is None:
            continue
        start = job.started_at
        before = [
            other
            for other in done
            if other is not job and other.started_at and other.started_at <= start
        ]
        if len(before) >= GATE_MIN_FANIN and all(_ended_by(other, start) for other in before):
            gates.add(job.job_id)
    return [replace(job, gate=job.job_id in gates) for job in jobs]


def _ended_by(job: Job, at: datetime) -> bool:
    return (
        job.completed_at is not None
        and (job.completed_at - at).total_seconds() <= TOLERANCE_SECONDS
    )


def critical_path(run: Run) -> list[Link]:
    """The chain of jobs that set the run's end: from the last to finish, back through each job whose end let it start.

    The API does not give ``needs``; a job's ``created_at`` is when its needs were met, so the job before it on the
    path is the one that finished last no later than that.
    """
    jobs = [
        job
        for job in run.finished_jobs
        if job.completed_at is not None and job.created_at is not None
    ]
    if not jobs:
        return []

    def last(candidates: Iterable[Job]) -> Job | None:
        return max(
            candidates, key=lambda job: (job.completed_at, job.duration_seconds or 0), default=None
        )

    chain = [last(jobs)]
    for _ in range(len(jobs)):
        current = chain[0]
        if current is None or current.created_at is None:
            break
        limit = current.created_at.timestamp() + TOLERANCE_SECONDS
        earlier = last(
            job for job in jobs
            if job not in chain and job.completed_at is not None and job.completed_at.timestamp() <= limit
        )  # fmt: skip
        if earlier is None:
            break
        chain.insert(0, earlier)
    links: list[Link] = []
    previous_end = run.started_at
    for job in chain:
        if job is None:
            continue
        links.append(
            Link(
                job=job,
                wait_seconds=seconds(previous_end, job.created_at) or 0,
                queue_seconds=job.queue_seconds or 0,
                duration_seconds=job.duration_seconds or 0,
            )
        )
        previous_end = job.completed_at
    return links


@dataclass(slots=True)
class Collection:
    """Everything the report reads: the head commit's runs, the branch's earlier runs, and what went missing."""

    repository: str
    sha: str
    pull_request: int | None
    branch: str | None
    primary_workflow: str | None
    runs: list[Run]
    earlier_runs: list[Run]
    branch_read: bool
    gaps: list[Gap]
    phases: Phases
    self_job: str | None = None


def _jobs(source: Source, repository: str, run: Run, phases: Phases) -> None:
    items, whole = listing(
        source, f"/repos/{repository}/actions/runs/{run.run_id}/jobs?filter=latest", "jobs"
    )
    run.jobs = mark_gates([job_from_api(item, phases) for item in items])
    run.jobs_complete = whole
    if run.attempt > 1:
        everything, _ = listing(
            source, f"/repos/{repository}/actions/runs/{run.run_id}/jobs?filter=all", "jobs"
        )
        earlier = [job_from_api(item, phases) for item in everything]
        run.earlier_attempt_seconds = sum(
            job.duration_seconds or 0
            for job in earlier
            if job.attempt < run.attempt and job.counted
        )


def _branch_runs(
    source: Source, repository: str, branch: str, phases: Phases, head: set[int]
) -> tuple[list[Run], bool]:
    query = urllib.parse.urlencode({"branch": branch, "event": "pull_request"})
    items, whole = listing(source, f"/repos/{repository}/actions/runs?{query}", "workflow_runs")
    runs = [run_from_api(item) for item in items]
    newest: dict[str, datetime] = {}
    for run in runs:
        if run.created_at is not None:
            newest[run.workflow] = max(run.created_at, newest.get(run.workflow, run.created_at))
    earlier: list[Run] = []
    for run in runs:
        if run.run_id in head:
            continue
        everything, complete = listing(
            source, f"/repos/{repository}/actions/runs/{run.run_id}/jobs?filter=all", "jobs"
        )
        jobs = [job_from_api(item, phases) for item in everything]
        run.jobs = mark_gates([job for job in jobs if job.attempt == run.attempt])
        run.jobs_complete = complete
        run.earlier_attempt_seconds = sum(
            job.duration_seconds or 0 for job in jobs if job.attempt < run.attempt and job.counted
        )
        # Superseded: cancelled while a newer run of the same workflow, branch and event exists.
        run.superseded = (
            run.created_at is not None and newest.get(run.workflow, run.created_at) > run.created_at
        )
        earlier.append(run)
    return earlier, whole and all(run.jobs_complete for run in earlier)


def collect(
    source: Source,
    repository: str,
    sha: str,
    phases: Phases,
    pull_request: int | None = None,
    primary_workflow: str | None = None,
    self_job: str | None = None,
) -> Collection:
    items, _ = listing(source, f"/repos/{repository}/actions/runs?head_sha={sha}", "workflow_runs")
    runs = sorted(
        (run_from_api(item) for item in items),
        key=lambda run: (run.started_at or datetime.max.replace(tzinfo=UTC), run.run_id),
    )
    for run in runs:
        _jobs(source, repository, run, phases)
    branch = next((run.branch for run in runs if run.branch), None)
    if pull_request is not None:
        body = source.get(f"/repos/{repository}/pulls/{pull_request}")
        head = body.get("head") if isinstance(body, dict) else None
        if isinstance(head, dict) and head.get("ref"):
            branch = str(head["ref"])
    earlier: list[Run] = []
    branch_read = False
    if branch is not None and pull_request is not None:
        earlier, branch_read = _branch_runs(
            source, repository, branch, phases, {run.run_id for run in runs}
        )
    return Collection(
        repository=repository,
        sha=sha,
        pull_request=pull_request,
        branch=branch,
        primary_workflow=primary_workflow,
        runs=runs,
        earlier_runs=earlier,
        branch_read=branch_read,
        gaps=list(source.gaps),
        phases=phases,
        self_job=self_job,
    )


def primary_run(collection: Collection) -> Run | None:
    """The run the person waits on: the primary workflow's newest run, else the longest."""
    named = [run for run in collection.runs if run.workflow == collection.primary_workflow]
    if named:
        return max(
            named, key=lambda run: (run.started_at or datetime.min.replace(tzinfo=UTC), run.run_id)
        )
    return max(collection.runs, key=lambda run: run.wall_seconds or 0, default=None)


def _phase_totals(runs: Iterable[Run]) -> dict[str, list[int]]:
    totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for run in runs:
        for job in run.finished_jobs:
            for step in job.steps:
                if step.counts:
                    totals[step.phase][0] += step.counted_seconds
                    totals[step.phase][1] += 1
    return totals


def _unfinished(run: Run) -> list[str]:
    names = [job.name for job in run.jobs if job.executed and not job.finished]
    names += [job.name for job in run.jobs if job.status != "completed" and not job.executed]
    return names


def final_walls(collection: Collection) -> frozenset[str]:
    """The runs whose wall is final though GitHub still calls them running: only this report's own job is unfinished.

    The record's ``wall_complete`` keeps its meaning (the run completed); this is for the wording alone.
    """
    if collection.self_job is None:
        return frozenset()
    return frozenset(
        str(run.run_id)
        for run in collection.runs
        if run.status != "completed" and _unfinished(run) == [collection.self_job]
    )


def _data_quality(collection: Collection) -> dict[str, object]:
    issues: list[dict[str, object]] = [
        {
            "kind": "api_gap",
            "detail": f"GET {gap.path} answered {gap.status or 'nothing'}: {gap.reason}",
        }
        for gap in collection.gaps
    ]
    unclassified: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    overlapped = 0
    for run in collection.runs:
        unfinished = _unfinished(run)
        if unfinished:
            own = collection.self_job is not None and unfinished == [collection.self_job]
            issues.append(
                {
                    "kind": "in_progress",
                    "detail": (
                        f"{run.workflow} run {run.run_id} was still running ({', '.join(sorted(set(unfinished)))}"
                        f"{', this report' if own else ''}): its wall ends at its last finished job"
                    ),
                }
            )
        carried = [job.name for job in run.jobs if job.carried]
        if carried:
            issues.append(
                {
                    "kind": "carried_jobs",
                    "detail": (
                        f"{run.workflow} run {run.run_id} attempt {run.attempt} kept {len(carried)} jobs from an earlier "
                        "attempt; they count in that attempt's machine time, not this one's"
                    ),
                }
            )
        for job in run.finished_jobs:
            for step in job.steps:
                if step.counts and step.phase == UNCLASSIFIED:
                    key = ("verb", step.verb) if step.verb is not None else ("generated", step.name)
                    unclassified[key][0] += 1
                    unclassified[key][1] += step.counted_seconds
                overlapped += step.overlapped
    if overlapped:
        issues.append(
            {
                "kind": "overlapping_steps",
                "detail": f"{overlapped} steps began before the step before them ended; each counts only its own time",
            }
        )
    if collection.pull_request is None:
        issues.append(
            {
                "kind": "no_pull_request",
                "detail": "no pull request given: no whole-pull-request total",
            }
        )
    elif not collection.branch_read:
        issues.append(
            {
                "kind": "branch_incomplete",
                "detail": f"the earlier runs of {collection.branch} were not all read",
            }
        )
    if len(collection.phases.names) > len(PHASE_COLOURS):
        issues.append(
            {
                "kind": "too_many_phases",
                "detail": f"{len(collection.phases.names)} phases, {len(PHASE_COLOURS)} colours: the rest are grey",
            }
        )
    return {
        "complete": not collection.gaps,
        "issues": issues,
        "unclassified": [
            {"kind": kind, "name": name, "steps": count, "seconds": total}
            for (kind, name), (count, total) in sorted(
                unclassified.items(), key=lambda item: -item[1][1]
            )
        ],
    }


def _step_record(step: Step) -> dict[str, object]:
    return {
        "name": step.name,
        "number": step.number,
        "phase": step.phase,
        "verb": step.verb,
        "conclusion": step.conclusion,
        "started_at": _iso(step.started_at),
        "completed_at": _iso(step.completed_at),
        "seconds": step.counted_seconds,
    }


def _offset(run: Run, at: datetime | None) -> int | None:
    if run.started_at is None or at is None:
        return None
    return round((at - run.started_at).total_seconds())


def _job_record(run: Run, job: Job, on_path: set[int]) -> dict[str, object]:
    result = OTEL_TASK_RESULT.get(job.conclusion or "")
    if job.conclusion == "cancelled" and job.failed_step is not None:
        result = "failure"
    return {
        "cicd.pipeline.task.name": job.name,
        "cicd.pipeline.task.run.id": str(job.job_id),
        "cicd.pipeline.task.run.url.full": job.url,
        "cicd.pipeline.task.run.result": result,
        "cicd.worker.name": job.runner,
        "attempt": job.attempt,
        "outcome": job.outcome,
        "conclusion": job.conclusion,
        "created_at": _iso(job.created_at),
        "started_at": _iso(job.started_at),
        "completed_at": _iso(job.completed_at),
        "queue_seconds": job.queue_seconds,
        "duration_seconds": job.duration_seconds,
        "start_offset_seconds": None
        if job.carried or not job.executed
        else _offset(run, job.started_at),
        "end_offset_seconds": None
        if job.carried or not job.executed
        else _offset(run, job.completed_at),
        "gate": job.gate,
        "carried": job.carried,
        "planned_skip": job.planned_skip,
        "critical": job.job_id in on_path,
        "failed_step": job.failed_step,
        "steps": [_step_record(step) for step in job.steps],
    }


def _run_record(run: Run) -> dict[str, object]:
    path = critical_path(run)
    on_path = {link.job.job_id for link in path}
    outcome = run.outcome
    return {
        "cicd.pipeline.name": run.workflow,
        "cicd.pipeline.run.id": str(run.run_id),
        "cicd.pipeline.run.url.full": run.url,
        "cicd.pipeline.result": OTEL_RESULT.get(outcome),
        "attempt": run.attempt,
        "event": run.event,
        "outcome": outcome,
        "started_at": _iso(run.started_at),
        "ended_at": _iso(run.ended_at),
        "wall_complete": run.status == "completed",
        "wall_seconds": run.wall_seconds,
        "queue_seconds": run.queue_seconds,
        "job_seconds": run.job_seconds,
        "job_queue_seconds": run.job_queue_seconds,
        "earlier_attempt_job_seconds": run.earlier_attempt_seconds,
        "culprits": [job.name for job in run.culprits],
        "critical_path": [
            {
                "cicd.pipeline.task.name": link.job.name,
                "cicd.pipeline.task.run.id": str(link.job.job_id),
                "wait_seconds": link.wait_seconds,
                "queue_seconds": link.queue_seconds,
                "duration_seconds": link.duration_seconds,
            }
            for link in path
        ],
        "jobs": [_job_record(run, job, on_path) for job in run.jobs],
    }


def _slowest(collection: Collection) -> list[dict[str, object]]:
    steps = [
        (step, job, run)
        for run in collection.runs
        for job in run.finished_jobs
        for step in job.steps
        if step.counts and step.counted_seconds > 0
    ]
    steps.sort(key=lambda item: (-item[0].counted_seconds, item[1].name, item[0].number))
    return [
        {
            "name": step.name,
            "phase": step.phase,
            "seconds": step.counted_seconds,
            "cicd.pipeline.task.name": job.name,
            "cicd.pipeline.task.run.url.full": job.url,
            "cicd.pipeline.run.id": str(run.run_id),
        }
        for step, job, run in steps[:SLOWEST_STEPS]
    ]


def build_record(collection: Collection, generated_at: datetime) -> dict[str, object]:
    """The ``ci-timing.v1`` record of a collection."""
    primary = primary_run(collection)
    job_seconds = sum(run.job_seconds for run in collection.runs)
    earlier_attempts = sum(run.earlier_attempt_seconds for run in collection.runs)
    queues = [job.queue_seconds or 0 for run in collection.runs for job in run.finished_jobs]
    totals = _phase_totals(collection.runs)
    step_seconds = sum(total for total, _ in totals.values()) or 1
    whole_pr: dict[str, object] | None = None
    if collection.pull_request is not None:
        earlier = collection.earlier_runs
        earlier_seconds = sum(run.job_seconds + run.earlier_attempt_seconds for run in earlier)
        outcomes = Counter(run.outcome for run in earlier)
        whole_pr = {
            "runs": len(collection.runs) + len(earlier),
            "earlier_runs": len(earlier),
            "job_seconds": job_seconds + earlier_attempts + earlier_seconds,
            "earlier_job_seconds": earlier_seconds,
            "earlier_outcomes": dict(sorted(outcomes.items())),
            "complete": collection.branch_read,
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(generated_at),
        "repository": collection.repository,
        "vcs.ref.head.revision": collection.sha,
        "vcs.ref.head.name": collection.branch,
        "vcs.change.id": None if collection.pull_request is None else str(collection.pull_request),
        "primary_run_id": None if primary is None else str(primary.run_id),
        "summary": {
            "wall_seconds": None if primary is None else primary.wall_seconds,
            "wall_complete": primary is not None and primary.status == "completed",
            "queue_seconds": None if primary is None else primary.queue_seconds,
            "job_seconds": job_seconds,
            "job_queue_seconds": sum(queues),
            "longest_job_queue_seconds": max(queues, default=0),
            "earlier_attempt_job_seconds": earlier_attempts,
            "runs": len(collection.runs),
        },
        "pull_request_total": whole_pr,
        "phases": [
            {
                "phase": phase,
                "seconds": total,
                "steps": count,
                "share": round(total / step_seconds, 4),
            }
            for phase, (total, count) in sorted(
                totals.items(), key=lambda item: (-item[1][0], item[0])
            )
        ],
        "phase_order": phase_order(collection.phases),
        "runs": [_run_record(run) for run in collection.runs],
        "slowest_steps": _slowest(collection),
        "data_quality": _data_quality(collection),
    }


def phase_order(phases: Phases) -> list[str]:
    """Every phase in its fixed colour order: the dictionary's phases as it lists them, then runner and unclassified."""
    return [*phases.names, RUNNER_PHASE, UNCLASSIFIED]


def duration(total: int | None) -> str:
    if total is None:
        return "n/a"
    hours, rest = divmod(int(total), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def comment(record: Mapping[str, object], final: Container[str] = ()) -> str:
    """The sticky comment: headline numbers, time by phase, the critical path and the page's link."""
    summary = _mapping(record["summary"])
    sha = str(record["vcs.ref.head.revision"])[:7]
    lines = [COMMENT_MARKER, f"### CI timing for `{sha}`", ""]
    wall = duration(_int(summary.get("wall_seconds")))
    if not summary.get("wall_complete") and record.get("primary_run_id") not in final:
        wall += " so far"
    lines.append(
        f"**Wall** {wall} · **Job time** {duration(_int(summary.get('job_seconds')))} · "
        f"**Queue** {duration(_int(summary.get('queue_seconds')))} to the first job, "
        f"{duration(_int(summary.get('job_queue_seconds')))} across jobs"
    )
    total = record.get("pull_request_total")
    if isinstance(total, dict):
        lines.append(
            f"**Whole pull request** {duration(_int(total.get('job_seconds')))} of job time over "
            f"{total.get('runs')} runs" + ("" if total.get("complete") else " (incomplete)")
        )
    lines += ["", "| Phase | Time | Share |", "| --- | ---: | ---: |"]
    for phase in _list(record["phases"]):
        row = _mapping(phase)
        lines.append(
            f"| {row['phase']} | {duration(_int(row['seconds']))} | {float(str(row['share'])):.0%} |"
        )
    path = _primary_path(record)
    if path:
        lines += ["", "**Critical path** " + " → ".join(path)]
    quality = _mapping(record["data_quality"])
    if not quality.get("complete") or quality.get("unclassified"):
        lines += ["", f"Data quality: {len(_list(quality['issues']))} notes, "
                  f"{len(_list(quality['unclassified']))} unclassified step names; the page lists them."]  # fmt: skip
    lines += ["", f"[Where the time went]({PAGE_URL_PLACEHOLDER})", ""]
    return "\n".join(lines)


def _primary_path(record: Mapping[str, object]) -> list[str]:
    primary = record.get("primary_run_id")
    for run in _list(record["runs"]):
        row = _mapping(run)
        if row["cicd.pipeline.run.id"] == primary:
            return [
                f"{_mapping(link)['cicd.pipeline.task.name']} ({duration(_int(_mapping(link)['duration_seconds']))})"
                for link in _list(row["critical_path"])
            ]
    return []


def _mapping(value: object) -> Mapping[str, object]:
    return value if isinstance(value, dict) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _int(value: object) -> int | None:
    return value if isinstance(value, int) else None


# The categorical palette (dataviz reference instance), light and dark steps, in fixed slot order.
PHASE_COLOURS: Final = (
    ("#257de0", "#338ced"),
    ("#f47230", "#e76624"),
    ("#00b894", "#00a888"),
    ("#f2a600", "#d28e05"),
    ("#ee7fac", "#e24d8b"),
    ("#008a17", "#0aac23"),
    ("#6a4ce2", "#9887ef"),
    ("#ec4647", "#eb6263"),
)
NEUTRAL_COLOURS: Final = {
    RUNNER_PHASE: ("#c2c2c2", "#5a5a5a"),
    UNCLASSIFIED: ("#8a8a8a", "#7a7a7a"),
}
OVERFLOW_COLOUR: Final = ("#a8a8a8", "#6b6b6b")


def _phase_slots(order: Sequence[str]) -> dict[str, str]:
    """Each phase's CSS class, by its place in the dictionary's fixed order, never by its rank in this report."""
    return {phase: f"p{index}" for index, phase in enumerate(order)}


def _css(order: Sequence[str]) -> str:
    colours = [
        NEUTRAL_COLOURS.get(phase)
        or (PHASE_COLOURS[index] if index < len(PHASE_COLOURS) else OVERFLOW_COLOUR)
        for index, phase in enumerate(order)
    ]
    light_vars = "".join(f"--p{index}:{light};" for index, (light, _) in enumerate(colours))
    dark = [f"--p{index}:{dark};" for index, (_, dark) in enumerate(colours)]
    rules = "".join(
        f".p{index}{{fill:var(--p{index});background:var(--p{index})}}"
        for index in range(len(colours))
    )
    return (
        ":root{color-scheme:light dark;--surface:#fff;--plane:#f9f9f9;--ink:#191919;--ink2:#666;--grid:#e7e7e7;"
        f"--axis:#c2c2c2;--queue:#9c9c9c;--bad:#dc3c3d;{light_vars}}}"
        "@media (prefers-color-scheme:dark){:root{--surface:#191919;--plane:#0b0b0b;--ink:#efefef;--ink2:#9c9c9c;"
        f"--grid:#303030;--axis:#474747;--queue:#6b6b6b;{''.join(dark)}}}}}"
        "body{margin:0;background:var(--plane);color:var(--ink);font:14px/1.45 system-ui,-apple-system,'Segoe UI',"
        "sans-serif}main{max-width:1100px;margin:0 auto;padding:24px}section{background:var(--surface);border:1px "
        "solid var(--grid);border-radius:8px;padding:16px 20px;margin:16px 0}h1{font-size:20px;margin:0 0 4px}"
        "h2{font-size:16px;margin:0 0 12px}a{color:inherit}.muted{color:var(--ink2)}"
        ".tiles{display:flex;flex-wrap:wrap;gap:12px}.tile{flex:1 1 180px;border:1px solid var(--grid);border-radius:"
        "6px;padding:10px 12px}.tile b{display:block;font-size:24px;font-weight:600}.tile span{color:var(--ink2)}"
        "table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:4px 8px;border-bottom:1px solid "
        "var(--grid);vertical-align:top}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}"
        ".sw{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}"
        "svg text{fill:var(--ink);font-size:11px}svg .t2{fill:var(--ink2)}svg .grid{stroke:var(--grid)}"
        "svg .queue{stroke:var(--queue);stroke-width:2}svg .rest{fill:var(--grid)}"
        "details>summary{cursor:pointer;font-weight:600;margin:8px 0}.legend span{margin-right:14px;white-space:"
        f"nowrap}}.bad{{color:var(--bad);font-weight:600}}{rules}"
    )


def _e(text: object) -> str:
    return html.escape(str(text), quote=True)


def _tiles(record: Mapping[str, object], final: Container[str] = ()) -> str:
    summary = _mapping(record["summary"])
    total = _mapping(record.get("pull_request_total"))
    settled = summary.get("wall_complete") or record.get("primary_run_id") in final
    wall_note = "" if settled else " so far"
    tiles = [
        (
            duration(_int(summary.get("wall_seconds"))) + wall_note,
            "wall, the primary run's start to its end",
        ),
        (duration(_int(summary.get("job_seconds"))), "job time across this commit's runs"),
        (
            duration(_int(summary.get("queue_seconds"))),
            f"queue to the first job; {duration(_int(summary.get('job_queue_seconds')))} across jobs, longest "
            f"{duration(_int(summary.get('longest_job_queue_seconds')))}",
        ),
    ]
    if total:
        tiles.append(
            (
                duration(_int(total.get("job_seconds"))),
                f"job time for the whole pull request, over {total.get('runs')} runs"
                + ("" if total.get("complete") else " (incomplete)"),
            )
        )
    if summary.get("earlier_attempt_job_seconds"):
        tiles.append(
            (duration(_int(summary["earlier_attempt_job_seconds"])), "job time of earlier attempts")
        )
    body = "".join(
        f'<div class="tile"><b>{_e(value)}</b><span>{_e(label)}</span></div>'
        for value, label in tiles
    )
    return f'<div class="tiles">{body}</div>'


def _path_section(record: Mapping[str, object]) -> str:
    rows = []
    for run in _list(record["runs"]):
        row = _mapping(run)
        if row["cicd.pipeline.run.id"] != record.get("primary_run_id"):
            continue
        jobs = {
            _mapping(job)["cicd.pipeline.task.run.id"]: _mapping(job) for job in _list(row["jobs"])
        }
        for link in _list(row["critical_path"]):
            item = _mapping(link)
            job = jobs.get(item["cicd.pipeline.task.run.id"], {})
            rows.append(
                f'<tr><td><a href="{_e(job.get("cicd.pipeline.task.run.url.full", ""))}">'
                f"{_e(item['cicd.pipeline.task.name'])}</a>{' (gate)' if job.get('gate') else ''}</td>"
                f'<td class="n">{duration(_int(item["wait_seconds"]))}</td>'
                f'<td class="n">{duration(_int(item["queue_seconds"]))}</td>'
                f'<td class="n">{duration(_int(item["duration_seconds"]))}</td></tr>'
            )
    if not rows:
        return '<p class="muted">No finished job to trace.</p>'
    return (
        '<p class="muted">From the run\'s start, each job waited for the one above it to finish, waited for a '
        "machine, then ran. The API does not give <code>needs</code>: a job's predecessor is the one that "
        "finished last before its needs were met.</p><table><thead><tr><th>Job</th><th class=n>Waited on the job "
        f"before</th><th class=n>Queued</th><th class=n>Ran</th></tr></thead><tbody>{''.join(rows)}</tbody></table>"
    )


LABEL_WIDTH: Final = 330
CHART_WIDTH: Final = 1000
MAX_TICKS: Final = 10
ROW_HEIGHT: Final = 18


def _ticks(span: int) -> list[int]:
    for step in (30, 60, 120, 300, 600, 900, 1800, 3600):
        if span / step <= MAX_TICKS:
            return list(range(0, span + 1, step))
    return [0, span]


def _job_bar(job: Mapping[str, object], y: int, scale: float, slots: Mapping[str, str]) -> str:
    start = _int(job.get("start_offset_seconds")) or 0
    end = _int(job.get("end_offset_seconds"))
    created = job.get("created_at")
    queue = _int(job.get("queue_seconds")) or 0
    x0 = LABEL_WIDTH + start * scale
    parts = []
    if queue and isinstance(created, str):
        parts.append(
            f'<line class="queue" x1="{x0 - queue * scale:.1f}" x2="{x0:.1f}" y1="{y + 8}" y2="{y + 8}"/>'
        )
    if end is not None:
        parts.append(f'<rect class="rest" x="{x0:.1f}" y="{y + 3}" width="{max(1.0, (end - start) * scale):.1f}" '
                     'height="11" rx="2"/>')  # fmt: skip
    job_start = parse_time(job.get("started_at"))
    for step in _list(job.get("steps")):
        row = _mapping(step)
        begun = parse_time(row.get("started_at"))
        counted = _int(row.get("seconds")) or 0
        if not counted or begun is None or job_start is None:
            continue
        ended = parse_time(row.get("completed_at"))
        offset = start + ((ended - job_start).total_seconds() - counted if ended else 0)
        parts.append(
            f'<rect class="{slots.get(str(row["phase"]), "")}" x="{LABEL_WIDTH + offset * scale:.1f}" y="{y + 3}" '
            f'width="{max(0.5, counted * scale - 0.5):.1f}" height="11"><title>{_e(row["name"])}: '
            f"{_e(row['phase'])}, {duration(counted)}</title></rect>"
        )
    return "".join(parts)


def _waterfall(run: Mapping[str, object], slots: Mapping[str, str]) -> str:
    jobs = [
        _mapping(job) for job in _list(run["jobs"])
        if not _mapping(job).get("planned_skip") and not _mapping(job).get("carried")
        and _mapping(job).get("start_offset_seconds") is not None
    ]  # fmt: skip
    jobs.sort(
        key=lambda job: (
            _int(job.get("start_offset_seconds")) or 0,
            str(job["cicd.pipeline.task.name"]),
        )
    )
    span = (
        max(
            [_int(run.get("wall_seconds")) or 0]
            + [_int(job.get("end_offset_seconds")) or 0 for job in jobs]
        )
        or 1
    )
    scale = (CHART_WIDTH - LABEL_WIDTH - 70) / span
    height = 24 + ROW_HEIGHT * len(jobs)
    out = [f'<svg viewBox="0 0 {CHART_WIDTH} {height}" width="100%" role="img" '
           f'aria-label="Job waterfall of {_e(run["cicd.pipeline.name"])}">']  # fmt: skip
    for tick in _ticks(span):
        x = LABEL_WIDTH + tick * scale
        out.append(f'<line class="grid" x1="{x:.1f}" x2="{x:.1f}" y1="14" y2="{height}"/>'
                   f'<text class="t2" x="{x:.1f}" y="10" text-anchor="middle">{duration(tick)}</text>')  # fmt: skip
    for index, job in enumerate(jobs):
        y = 18 + index * ROW_HEIGHT
        name = str(job["cicd.pipeline.task.name"])
        marks = (
            ("◆ " if job.get("critical") else "") + name + (" (gate)" if job.get("gate") else "")
        )
        weight = ' font-weight="600"' if job.get("critical") else ""
        outcome = str(job.get("outcome"))
        status = "" if outcome == "passed" else f" — {outcome}"
        out.append(
            f'<a href="{_e(job.get("cicd.pipeline.task.run.url.full", ""))}"><text x="{LABEL_WIDTH - 8}" y="{y + 12}" '
            f'text-anchor="end"{weight}>{_e(marks[:52])}</text></a>'
            f"<g><title>{_e(name)}: queued {duration(_int(job.get('queue_seconds')))}, ran "
            f"{duration(_int(job.get('duration_seconds')))}{_e(status)}</title>"
            f"{_job_bar(job, y, scale, slots)}</g>"
            f'<text class="t2" x="{LABEL_WIDTH + (_int(job.get("end_offset_seconds")) or 0) * scale + 6:.1f}" '
            f'y="{y + 12}">{duration(_int(job.get("duration_seconds")))}{_e(status)}</text>'
        )
    out.append("</svg>")
    skipped = [
        str(_mapping(job)["cicd.pipeline.task.name"])
        for job in _list(run["jobs"])
        if _mapping(job).get("planned_skip")
    ]
    carried = [
        str(_mapping(job)["cicd.pipeline.task.name"])
        for job in _list(run["jobs"])
        if _mapping(job).get("carried")
    ]
    notes = []
    if skipped:
        notes.append(f"Planned skips (no runner): {_e(', '.join(skipped))}.")
    if carried:
        notes.append(f"Kept from an earlier attempt, not drawn: {_e(', '.join(carried))}.")
    return "".join(out) + "".join(f'<p class="muted">{note}</p>' for note in notes)


def _legend(order: Sequence[str], slots: Mapping[str, str]) -> str:
    items = "".join(f'<span><i class="sw {slots[phase]}"></i>{_e(phase)}</span>' for phase in order)
    return (
        f'<p class="legend">{items}<span><i class="sw" style="background:var(--grid)"></i>job time in no step</span>'
        "<span>— queued for a machine</span><span>◆ on the critical path</span></p>"
    )


def _runs_section(
    record: Mapping[str, object],
    slots: Mapping[str, str],
    order: Sequence[str],
    final: Container[str] = (),
) -> str:
    parts = [_legend(order, slots)]
    for run in _list(record["runs"]):
        row = _mapping(run)
        primary = row["cicd.pipeline.run.id"] == record.get("primary_run_id")
        culprits = _list(row.get("culprits"))
        culprit = (
            f' <span class="bad">failed: {_e(", ".join(map(str, culprits)))}</span>'
            if culprits
            else ""
        )
        wall = duration(_int(row.get("wall_seconds"))) + (
            "" if row.get("wall_complete") or row["cicd.pipeline.run.id"] in final else " so far"
        )
        parts.append(
            f"<details{' open' if primary else ''}><summary>{_e(row['cicd.pipeline.name'])} — "
            f"{_e(row['outcome'])}, wall {wall}, job time {duration(_int(row.get('job_seconds')))}, attempt "
            f'{_e(row["attempt"])}{culprit}</summary><p><a href="{_e(row["cicd.pipeline.run.url.full"])}">'
            f"Run {_e(row['cicd.pipeline.run.id'])} on GitHub</a></p>{_waterfall(row, slots)}</details>"
        )
    return "".join(parts)


def _phase_section(record: Mapping[str, object], slots: Mapping[str, str]) -> str:
    phases = [_mapping(phase) for phase in _list(record["phases"])]
    if not phases:
        return '<p class="muted">No step finished.</p>'
    top = max(_int(phase["seconds"]) or 0 for phase in phases) or 1
    width = CHART_WIDTH - 360
    out = [f'<svg viewBox="0 0 {CHART_WIDTH} {len(phases) * 24 + 4}" width="100%" role="img" '
           'aria-label="Step time by phase">']  # fmt: skip
    for index, phase in enumerate(phases):
        y = index * 24
        total = _int(phase["seconds"]) or 0
        bar = max(1.0, total / top * width)
        out.append(
            f'<text x="150" y="{y + 15}" text-anchor="end">{_e(phase["phase"])}</text>'
            f'<rect class="{slots.get(str(phase["phase"]), "")}" x="160" y="{y + 4}" width="{bar:.1f}" height="14" '
            f'rx="3"><title>{_e(phase["phase"])}: {duration(total)}</title></rect>'
            f'<text class="t2" x="{168 + bar:.1f}" y="{y + 15}">{duration(total)} · '
            f"{float(str(phase['share'])):.0%} · {_e(phase['steps'])} steps</text>"
        )
    out.append("</svg>")
    return (
        '<p class="muted">Step time of this commit\'s runs, added up across jobs that ran at once, so it exceeds the '
        "wall. A step's phase is that of the longest verb its name starts with in the step verb dictionary.</p>" + "".join(out)
    )


def _slowest_section(record: Mapping[str, object], slots: Mapping[str, str]) -> str:
    rows = "".join(
        f'<tr><td class="n">{duration(_int(step["seconds"]))}</td><td><i class="sw {slots.get(str(step["phase"]), "")}">'
        f"</i>{_e(step['phase'])}</td><td>{_e(step['name'])}</td><td><a "
        f'href="{_e(step["cicd.pipeline.task.run.url.full"])}">{_e(step["cicd.pipeline.task.name"])}</a></td></tr>'
        for step in map(_mapping, _list(record["slowest_steps"]))
    )
    return (
        "<table><thead><tr><th class=n>Time</th><th>Phase</th><th>Step</th><th>Job</th></tr></thead>"
        f"<tbody>{rows}</tbody></table>"
    )


def _quality_section(record: Mapping[str, object]) -> str:
    quality = _mapping(record["data_quality"])
    issues = "".join(
        f"<li>{_e(_mapping(issue)['detail'])}</li>" for issue in _list(quality["issues"])
    )
    unclassified = "".join(
        f"<tr><td>{_e(row['name'])}</td><td>{'not in the dictionary' if row['kind'] == 'verb' else 'named by GitHub'}"
        f'</td><td class="n">{_e(row["steps"])}</td><td class="n">{duration(_int(row["seconds"]))}</td></tr>'
        for row in map(_mapping, _list(quality["unclassified"]))
    )
    verdict = (
        "Every call GitHub was asked answered."
        if quality.get("complete")
        else (
            '<span class="bad">Some calls failed: the numbers leave out what they would have said.</span>'
        )
    )
    table = (
        "<h3>Unclassified steps</h3><table><thead><tr><th>Verb or step</th><th>Why</th><th class=n>Steps</th>"
        f"<th class=n>Time</th></tr></thead><tbody>{unclassified}</tbody></table>"
        if unclassified else "<p>Every step's verb is in the dictionary.</p>"
    )  # fmt: skip
    return f"<p>{verdict}</p><ul>{issues}</ul>{table}"


def render_html(record: Mapping[str, object], final: Container[str] = ()) -> str:
    """One self-contained page: inline CSS and SVG, ``<details>`` to drill down, no script and no external file.

    GitHub documents an artifact uploaded with ``archive: false`` as viewable in the browser for "simple HTML
    files (without links to CSS or JS)", and does not say whether a script in one runs; the page needs none.
    The record itself is ci-timing.json, beside it.
    """
    order = [str(phase) for phase in _list(record["phase_order"])]
    order += sorted({str(_mapping(p)["phase"]) for p in _list(record["phases"])} - set(order))
    slots = _phase_slots(order)
    sha = str(record["vcs.ref.head.revision"])
    change = record.get("vcs.change.id")
    title = f"CI timing for {sha[:7]}" + (f" (#{change})" if change else "")
    sections = [
        ("Headline", _tiles(record, final)),
        ("Critical path", _path_section(record)),
        ("Job waterfall", _runs_section(record, slots, order, final)),
        ("Time by phase", _phase_section(record, slots)),
        ("Slowest steps", _slowest_section(record, slots)),
        ("Data quality", _quality_section(record)),
    ]
    body = "".join(f"<section><h2>{_e(name)}</h2>{content}</section>" for name, content in sections)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
        f'content="width=device-width,initial-scale=1"><title>{_e(title)}</title><style>{_css(order)}</style></head>'
        f'<body><main><h1>{_e(title)}</h1><p class="muted">{_e(record["repository"])} · '
        f"{_e(record.get('vcs.ref.head.name') or '')} · <code>{_e(sha)}</code> · generated "
        f"{_e(record['generated_at'])}</p>{body}</main></body></html>\n"
    )


def write_outputs(record: Mapping[str, object], out: Path, final: Container[str] = ()) -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / JSON_FILE).write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (out / HTML_FILE).write_text(render_html(record, final), encoding="utf-8")
    (out / COMMENT_FILE).write_text(comment(record, final), encoding="utf-8")


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument("--sha", required=True, help="the head commit")
    parser.add_argument(
        "--pr", type=int, default=None, help="the pull request, for the whole pull request's total"
    )
    parser.add_argument(
        "--phases",
        type=Path,
        required=True,
        help="the step verb dictionary, step-verbs.json (or a conventions release's checks/data/index.json)",
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="the directory to write the three files to"
    )
    parser.add_argument(
        "--workflow",
        default=None,
        help="the workflow whose run is the headline (default: the longest run)",
    )
    parser.add_argument(
        "--self-job", default=None, help="this report's own job, expected to be still running"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--from-fixture", type=Path, default=None, help="read recorded answers instead of GitHub"
    )
    source.add_argument(
        "--record",
        type=Path,
        default=None,
        help="also write GitHub's answers, pruned, to a fixture",
    )
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        parser.error(f"--repo {args.repo!r} is not owner/name")
    if not re.fullmatch(r"[0-9a-f]{7,40}", args.sha):
        parser.error(f"--sha {args.sha!r} is not a commit")
    return args


def _source(args: argparse.Namespace) -> Source:
    if args.from_fixture is not None:
        return Fixture.load(args.from_fixture)
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not token:
        raise CiTimingError("set GH_TOKEN or GITHUB_TOKEN to read GitHub's API")
    github = GitHub(token, os.environ.get("GITHUB_API_URL") or "https://api.github.com")
    return github if args.record is None else Recorder(github)


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        phases = Phases.load(args.phases)
        source = _source(args)
        collection = collect(
            source, args.repo, args.sha, phases, args.pr, args.workflow, args.self_job
        )
        record = build_record(collection, datetime.now(UTC))
        write_outputs(record, args.out, final_walls(collection))
        if isinstance(source, Recorder) and args.record is not None:
            source.write(args.record)
    except CiTimingError as error:
        print(f"ci-timing: {error}", file=sys.stderr)
        return 2
    summary = _mapping(record["summary"])
    print(
        f"ci-timing: {len(collection.runs)} runs of {args.sha[:12]}, wall {duration(_int(summary['wall_seconds']))}, "
        f"job time {duration(_int(summary['job_seconds']))}, {len(collection.gaps)} gaps; wrote {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
