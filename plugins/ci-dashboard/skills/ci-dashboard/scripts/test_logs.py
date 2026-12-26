"""What a job's log says of its tests: which failed, and how many ran.

Every test tool ends by naming the tests that failed and how many ran, each in its own words, and GitHub keeps the log.
So nothing in a repository has to change for its tests to be counted. `read` knows these:

  Python       pytest, unittest
  JavaScript   Vitest, Jest, Playwright, Mocha (and Cypress, which prints as Mocha does), node:test, Bun, Deno
  Go           go test, gotestsum. Plain `go test` names what failed but says how many ran only with -v
  Rust         cargo test, cargo-nextest
  JVM          Maven Surefire, Gradle. Gradle says how many ran only when one failed, or when its test logging names
               the tests that passed
  .NET         dotnet test, with either of its runners
  Ruby         RSpec, Minitest, test-unit; split over processes by parallel_tests or test-queue too
  PHP          PHPUnit, Pest
  Elixir       ExUnit
  Swift        swift test: XCTest, Swift Testing
  Shell        Bats, and anything else that prints TAP
  Policy       terraform test and tofu test, opa test, conftest verify

Tests that run while an image is built (`docker build`) or in a container of `docker compose up` are read too.

A test's id is the file, package or class that holds it, `::`, and its name within: `tests/test_a.py::TestB::test_c`,
`src/a.test.ts::suite > name`, `example.com/pkg::TestA/b`. What failed as a whole, such as a file that did not load, has
no name after the `::`, nor the `::`.

`ran` counts the tests that passed or failed, over every tool and every time one ran in the job; `skipped` those a tool
says it skipped. Both are None in a log no tool printed a total in.
"""

from __future__ import annotations

import re
from collections import Counter, deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TIMESTAMP = re.compile(r"^\ufeff?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z ")
# What a task runner puts before each line of a command: Task's `[api:_pytest] `, Turborepo's `web:test: ` and
# `@acme/web:test:unit: `, and `packages/web test: ` of pnpm's recursive run. Maven's `[ERROR] ` is its own.
TASK_PREFIX = re.compile(r"^(?!\[(?:INFO|WARNING|ERROR|DEBUG)\])(?:\[[\w:.-]+\] |@?[\w./-]+:[\w-]*test[\w:-]*: |[\w@./-]+ [\w:-]*test[\w:-]*: )")
# What `docker build` puts before each line of a step: the step's number and its seconds. A failed step's last lines come
# again below, with the seconds alone: left as they are, so that nothing counts twice.
BUILD_PREFIX = re.compile(r"^#\d+ \d+\.\d+(?: |$)")
# What `docker compose up` puts before each line of a container: `test-1  | `. A script that runs parts side by side may
# do the same with a part's name. Deno's last line, `ok | 3 passed | 0 failed`, is its own.
SERVICE_PREFIX = re.compile(r"^(?!(?:ok|FAILED) \| \d)[A-Za-z][\w.-]* +\|(?: |$)")
# What GitHub puts before a line one of its problem matchers took for an error.
ERROR_MARK = re.compile(r"^##\[(?:error|warning)\](?!Process completed)")
# What `shorten` leaves whole, how much it keeps of what comes before, and the lines it keeps there: those near one that
# may tell of a test. A tool may print a plan or a difference of many megabytes between a failed test's name and its end.
TAIL_BYTES = 2 * 1024 * 1024
HEAD_BYTES = 4 * 1024 * 1024
TELLING = re.compile(rb"(?i)fail|error|not ok|\btests?\b|\bpass|\bran \d|^\S+ +\d+\) |[=-]{60}|##\[group\]Run |"
                     + "|".join("✗✖✘×●✕").encode())
LINES_BEFORE = 4
LINES_AFTER = 12
MESSAGE_LIMIT = 300
TEST_ID_LIMIT = 1000


@dataclass(frozen=True)
class TestFailure:
    test_id: str
    kind: str  # `failed`, or `error`: it stopped before it could pass or fail
    message: str | None


@dataclass(frozen=True)
class LogTests:
    failures: tuple[TestFailure, ...] = ()
    ran: int | None = None
    skipped: int | None = None


@dataclass
class Found:
    """What one tool's reader found: (the holder, the name within it, the kind, the message), and the counts."""

    failures: list[tuple[str, str, str, str | None]]
    ran: int | None = None
    skipped: int = 0

    def fail(self, holder: str, name: str = "", message: str | None = None, kind: str = "failed") -> None:
        self.failures.append((holder, name, kind, message))

    def count(self, ran: object, skipped: object = 0) -> None:
        self.ran = (self.ran or 0) + int(str(ran))
        self.skipped += int(str(skipped or 0))


Reader = Callable[[Sequence[str], Found], None]


def clean(raw: str) -> str:
    """A log line as the tool printed it: GitHub's timestamp, colour codes, and the prefix of an image build, a container
    and a task runner removed."""
    line = TIMESTAMP.sub("", ANSI.sub("", raw.rstrip("\r\n")), count=1)
    line = TASK_PREFIX.sub("", ERROR_MARK.sub("", line, count=1), count=1)
    for prefix in (BUILD_PREFIX, SERVICE_PREFIX):
        if prefix.match(line):
            # The build or the container may run a task of its own.
            line = TASK_PREFIX.sub("", prefix.sub("", line, count=1), count=1)
    return line.rstrip()


def shorten(chunks: Iterable[bytes]) -> bytes:
    """A log as `read` needs it, however long it is: its last TAIL_BYTES whole, and before them only what is near a line that
    may tell of a test, at most HEAD_BYTES of it, the latest."""
    head, tail = bytearray(), bytearray()
    before: deque[bytes] = deque(maxlen=LINES_BEFORE)
    after = 0
    for chunk in chunks:
        tail += chunk
        if len(tail) < TAIL_BYTES + len(chunk):
            continue
        end = tail.rfind(b"\n", 0, len(tail) - TAIL_BYTES) + 1
        if not end and len(tail) > 2 * TAIL_BYTES:
            end = len(tail) - TAIL_BYTES  # one endless line
        for line in bytes(tail[:end]).splitlines(keepends=True):
            if TELLING.search(line):
                head += b"".join(before)
                before.clear()
                after = LINES_AFTER + 1
            if after:
                head += line
                after -= 1
            else:
                before.append(line)
        del tail[:end]
        if len(head) > HEAD_BYTES:
            over = len(head) - HEAD_BYTES
            del head[:head.find(b"\n", over) + 1 or over]
    return bytes(head + tail)


def read(text: str) -> LogTests:
    """The tests a job's log names as failed, each once, in the order it names them, and its counts."""
    lines = [clean(raw) for raw in text.split("\n")]
    failures: dict[tuple[str, str], TestFailure] = {}
    ran: int | None = None
    skipped = 0
    for reader in READERS:
        found = Found([])
        reader(lines, found)
        if found.ran is not None:
            ran = (ran or 0) + found.ran
            skipped += found.skipped
        for holder, name, kind, message in found.failures:
            test_id = (f"{holder}::{name}" if name else holder).strip()[:TEST_ID_LIMIT]
            said = " ".join((message or "").split())[:MESSAGE_LIMIT] or None
            known = failures.get((test_id, kind))
            if test_id and (known is None or (known.message is None and said)):
                failures[(test_id, kind)] = TestFailure(test_id, kind, said)
    return LogTests(tuple(failures.values()), ran, None if ran is None else skipped)


def _after(lines: Sequence[str], index: int, within: int = 6) -> str | None:
    """The next line that says something."""
    return next((line.strip() for line in lines[index + 1:index + 1 + within] if line.strip()), None)


def _numbers(text: str) -> dict[str, int]:
    """`3 failed, 5 passed` and `3 failed | 5 passed`, by word."""
    counts: dict[str, int] = {}
    for number, word in re.findall(r"(\d+) ([a-z]+)", text):
        counts[word] = counts.get(word, 0) + int(number)
    return counts


def _matches(pattern: re.Pattern[str], lines: Sequence[str]) -> Iterator[tuple[int, re.Match[str]]]:
    for index, line in enumerate(lines):
        match = pattern.match(line)
        if match:
            yield index, match


# --- Python -------------------------------------------------------------------------------------

PYTEST_START = re.compile(r"^=+ short test summary info =+$")
PYTEST_LINE = re.compile(r"^(?P<kind>FAILED|ERROR) (?P<rest>\S.*)$")
# pytest's last line: `1 failed, 5078 passed, 6 skipped in 330.73s (0:05:30)`, or `=== … in 3.2s ===`.
PYTEST_END = re.compile(r"^(?:=+ )?(?P<counts>\d+ [a-z]+(?:, \d+ [a-z ]+)*) in [\d.]+s(?: \([\d:, a-z]+\))?(?: =+)?$")


def _pytest(lines: Sequence[str], found: Found) -> None:
    in_summary = False
    for line in lines:
        if PYTEST_START.match(line):
            in_summary = True
            continue
        end = PYTEST_END.match(line)
        if end:
            in_summary = False
            # Subtests are counted beside the tests that hold them.
            counts = _numbers(re.sub(r"\d+ subtests \w+", "", end["counts"]))
            ran = sum(counts.get(word, 0) for word in ("passed", "failed", "error", "errors", "xfailed", "xpassed"))
            if ran or "skipped" in counts:
                found.count(ran, counts.get("skipped", 0))
            continue
        match = PYTEST_LINE.match(line) if in_summary else None
        if match:
            holder, _, message = match["rest"].partition(" - ")
            found.fail(holder.strip(), message=message, kind="failed" if match["kind"] == "FAILED" else "error")


UNITTEST_RAN = re.compile(r"^Ran (\d+) tests? in [\d.]+s$")
UNITTEST_SKIPPED = re.compile(r"^(?:OK|FAILED) \(.*?skipped=(\d+)")
UNITTEST_FAILED = re.compile(r"^(?P<kind>FAIL|ERROR): (?P<name>\S+) \((?P<holder>[\w.]+)\)")
UNITTEST_RULE = re.compile(r"^(={70}|-{70})$")


def _unittest(lines: Sequence[str], found: Found) -> None:
    for index, match in _matches(UNITTEST_RAN, lines):
        skipped = UNITTEST_SKIPPED.match(_after(lines, index) or "")
        among = int(skipped[1]) if skipped else 0
        found.count(int(match[1]) - among, among)
    for index, match in _matches(UNITTEST_FAILED, lines):
        if index == 0 or not UNITTEST_RULE.match(lines[index - 1]):
            continue
        said = None
        # The traceback's last line, past the rule under the test's name.
        for line in lines[index + 2:]:
            if UNITTEST_RULE.match(line):
                break
            if line and not line.startswith(" "):
                said = line
        holder = match["holder"].removesuffix(f".{match['name']}")
        found.fail(holder, match["name"], said, "failed" if match["kind"] == "FAIL" else "error")


# --- JavaScript ---------------------------------------------------------------------------------

SCRIPT = r"\S+\.(?:[cm]?[jt]sx?|vue|svelte)"
# What follows the counts of shards' reports merged into one: a time for each report.
VITEST_MERGED = re.compile(r"^\s*Per blob\s+\d")
VITEST_FILES = re.compile(r"^\s*Test Files {2}")
VITEST_COUNT = re.compile(r"^\s*Tests {2}(?P<counts>\d+ [a-z].*) \(\d+\)$")
# ` FAIL  src/a.test.ts > suite > name`, with a project's name before the file where there are several, ` FAIL  a.ts [
# a.ts ]` for a file that did not load. Tests that failed alike follow one another, and the message comes once.
VITEST_FAILED = re.compile(
    rf"^\s*FAIL {{2,}}(?:\|?[\w@/. ()-]+?\|? +)?(?P<file>{SCRIPT})(?: > (?P<name>.+)| \[ .+ \])?$")


# What Storybook's addon writes before a story's own message.
STORYBOOK_SAID = re.compile(r"^(?:\w*Error:|Click to debug the error directly in Storybook: \S+)$")


def _merged(after: Sequence[str]) -> bool:
    """Whether a summary is of shards' reports merged, which counts again what each shard counted."""
    for line in after:
        if VITEST_FILES.match(line):
            return False
        if VITEST_MERGED.match(line):
            return True
    return False


def _vitest(lines: Sequence[str], found: Found) -> None:
    waiting: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        match = VITEST_FAILED.match(line)
        if match:
            waiting.append((match["file"], match["name"] or ""))
            continue
        if waiting and line.strip() and not STORYBOOK_SAID.match(line):
            said = None if VITEST_FILES.match(line) or line.startswith("⎯") else line
            for file, name in waiting:
                found.fail(file, name, said, "failed" if name else "error")
            waiting = []
        counted = VITEST_COUNT.match(line)
        if counted and not _merged(lines[index + 1:index + 6]):
            counts = _numbers(counted["counts"])
            found.count(counts.get("passed", 0) + counts.get("failed", 0), counts.get("skipped", 0))


JEST_COUNT = re.compile(r"^Tests: +(?P<counts>\d.*), \d+ total$")
JEST_FILE = re.compile(rf"^(?:FAIL|PASS) (?:[\w@/. -]+? )?(?P<file>{SCRIPT})(?: \([\d.]+ m?s\))?$")
JEST_FAILED = re.compile(r"^ {2}● (?P<name>\S.*)$")


def _jest(lines: Sequence[str], found: Found) -> None:
    counted = [match for _, match in _matches(JEST_COUNT, lines)]
    if not counted:
        return
    for match in counted:
        counts = _numbers(match["counts"])
        found.count(counts.get("passed", 0) + counts.get("failed", 0), counts.get("skipped", 0))
    file = ""
    for index, line in enumerate(lines):
        named = JEST_FILE.match(line)
        if named:
            file = named["file"].removeprefix("./")
            continue
        failed = JEST_FAILED.match(line)
        if not failed or not file or failed["name"] in ("Console", "Validation Error:"):
            continue
        if failed["name"] == "Test suite failed to run":
            found.fail(file, "", _after(lines, index), "error")
        else:
            found.fail(file, failed["name"].replace(" › ", " > "), _after(lines, index))


PLAYWRIGHT_TEST = rf"(?:\[[^\]]+\] › )?(?P<file>{SCRIPT}):\d+:\d+(?: › (?P<name>.+?))?[ ─]*$"
PLAYWRIGHT_DETAIL = re.compile(rf"^ {{2}}\d+\) {PLAYWRIGHT_TEST}")
PLAYWRIGHT_LISTED = re.compile(rf"^ {{4}}{PLAYWRIGHT_TEST}")
PLAYWRIGHT_COUNT = re.compile(
    r"^ {2}(?P<number>\d+) (?P<what>failed|interrupted|flaky|skipped|did not run|passed)(?: \([\d.]+m?[smh]\))?$")
PLAYWRIGHT_FAILED = ("failed", "interrupted")
# Only the command says that a report is a merge of shards' reports; GitHub's next step ends it.
PLAYWRIGHT_MERGING = re.compile(r"\bplaywright merge-reports\b")
STEP_STARTED = re.compile(r"^(?:##\[group\]|::group::)Run ")
STEP_FAILED = re.compile(r"^##\[error\]Process completed with exit code \d+")
# How many lines may follow Playwright's last before its step ends: what npm or a task runner says of a failed command.
# After more than that, something else ran, and may be what failed.
PLAYWRIGHT_LAST_WORDS = 30


def _playwright(lines: Sequence[str], found: Found) -> None:
    messages: dict[tuple[str, str], str | None] = {}
    state, merging = "", False
    # With `failOnFlakyTests`, a test that passed on a retry fails the run, and is all the report names. It says nothing of
    # the setting: that the step failed right after a report with no other failure does.
    flaky: list[tuple[str, str, str | None]] = []
    broken, ended = False, 0
    for index, line in enumerate(lines):
        if STEP_FAILED.match(line) and not broken and index - ended <= PLAYWRIGHT_LAST_WORDS:
            for file, name, said in flaky:
                found.fail(file, name, f"Passed on a retry: {said}" if said else "Passed on a retry")
        if STEP_STARTED.match(line) or STEP_FAILED.match(line):
            flaky, broken = [], False
        # Merged reports count again what each shard counted.
        if PLAYWRIGHT_MERGING.search(line) or STEP_STARTED.match(line):
            merging = bool(PLAYWRIGHT_MERGING.search(line))
        count = PLAYWRIGHT_COUNT.match(line)
        if count:
            state, ended = count["what"], index
            broken = broken or state in PLAYWRIGHT_FAILED
            if merging:
                continue
            if state in ("skipped", "did not run"):
                found.count(0, count["number"])
            else:
                found.count(count["number"])
            continue
        detail = PLAYWRIGHT_DETAIL.match(line)
        if detail:
            messages[(detail["file"], detail["name"] or "")] = _after(lines, index)
            continue
        listed = PLAYWRIGHT_LISTED.match(line)
        if not listed:
            state = ""
            continue
        name = listed["name"] or ""
        test = (listed["file"], name.replace(" › ", " > "), messages.get((listed["file"], name)))
        if state in PLAYWRIGHT_FAILED:
            found.fail(*test)
        elif state == "flaky":
            flaky.append(test)


MOCHA_COUNT = re.compile(r"^\s{2,}(?P<number>\d+) (?P<what>passing|failing|pending)(?: \([\w ]+\))?$")
MOCHA_FAILED = re.compile(r"^\s{2,}\d+\) (?P<suite>\S.*)$")


def _mocha(lines: Sequence[str], found: Found) -> None:
    index = 0
    while index < len(lines):
        count = MOCHA_COUNT.match(lines[index])
        index += 1
        if not count:
            continue
        if count["what"] == "pending":
            found.count(0, count["number"])
            continue
        found.count(count["number"])
        left = int(count["number"]) if count["what"] == "failing" else 0
        while left and index < len(lines) and not MOCHA_COUNT.match(lines[index]):
            failed = MOCHA_FAILED.match(lines[index])
            index += 1
            if not failed:
                continue
            # The suites, one to a line and each further in, and last the test, which ends in a colon.
            names = [failed["suite"]]
            while not names[-1].endswith(":") and index < len(lines) and lines[index].strip():
                names.append(lines[index].strip())
                index += 1
            found.fail(names[0].rstrip(":"), " > ".join(names[1:]).rstrip(":"), _after(lines, index - 1))
            left -= 1


NODE_COUNT = re.compile(r"^(?:ℹ|#) (?P<what>tests|pass|fail|cancelled|skipped|todo) (?P<number>\d+)$")
NODE_FAILING = re.compile(r"^✖ failing tests:$")
NODE_AT = re.compile(r"^test at (?P<file>.+?):\d+:\d+$")
NODE_FAILED = re.compile(r"^✖ (?P<name>.+?)(?: \([\d.]+m?s\))?$")
# The same in TAP, where what failed is told apart by the block under it.
NODE_TAP_FAILED = re.compile(r"^(?P<indent>\s*)not ok \d+ - (?P<name>.+)$")
NODE_TAP_SAYS = re.compile(r"^\s+(?P<key>location|failureType|error): '(?P<value>.*)'$")
WORKSPACE = re.compile(r"^(?:file://)?/home/runner/_?work/[^/]+/[^/]+/")


def _node(lines: Sequence[str], found: Found) -> None:
    for _, match in _matches(NODE_COUNT, lines):
        if match["what"] in ("pass", "fail", "cancelled"):
            found.count(match["number"])
        elif match["what"] in ("skipped", "todo"):
            found.count(0, match["number"])
    file = None
    listing = False
    for index, line in enumerate(lines):
        listing = listing or bool(NODE_FAILING.match(line))
        if not listing:
            continue
        at = NODE_AT.match(line)
        if at:
            file = at["file"]
            continue
        failed = NODE_FAILED.match(line)
        if failed and file:
            found.fail(file, failed["name"], _after(lines, index))
            file = None
    if found.ran is None or listing:
        return
    for index, match in _matches(NODE_TAP_FAILED, lines):
        block: dict[str, str] = {}
        for line in lines[index + 2:index + 12]:
            says = NODE_TAP_SAYS.match(line)
            if says:
                block.setdefault(says["key"], says["value"])
        # A suite that failed because a test within it did says nothing of its own.
        if block.get("failureType") != "subtestsFailed" and "location" in block:
            where = WORKSPACE.sub("", block["location"]).rsplit(":", 2)[0]
            found.fail(where, match["name"], block.get("error"))


BUN_RAN = re.compile(r"^Ran \d+ tests? across \d+ files?\.")
BUN_COUNT = re.compile(r"^ *(?P<number>\d+) (?P<what>pass|fail|skip|todo)$")
BUN_FILE = re.compile(rf"^(?:##\[group\]|::group::)?(?P<file>{SCRIPT}):$")
BUN_FAILED = re.compile(r"^\(fail\) (?P<name>.+?)(?: \[[\d.]+m?s\])?$")


def _bun(lines: Sequence[str], found: Found) -> None:
    if not any(BUN_RAN.match(line) for line in lines):
        return
    file, said = "", None
    for line in lines:
        named, failed, count = BUN_FILE.match(line), BUN_FAILED.match(line), BUN_COUNT.match(line)
        if named:
            file, said = named["file"], None
        elif line.startswith("error: "):
            said = line.removeprefix("error: ")
        elif failed and file:
            found.fail(file, failed["name"], said)
            said = None
        elif count:
            if count["what"] in ("pass", "fail"):
                found.count(count["number"])
            else:
                found.count(0, count["number"])


DENO_COUNT = re.compile(r"^(?:ok|FAILED) \| (?P<counts>\d+ passed.*)$")
DENO_AT = re.compile(r"^(?P<name>\S.*) => (?P<file>\S+?):\d+:\d+$")


def _deno(lines: Sequence[str], found: Found) -> None:
    for _, match in _matches(DENO_COUNT, lines):
        # Steps are counted beside the tests that hold them.
        counts = _numbers(re.sub(r"\([^)]*\)", "", match["counts"]))
        found.count(counts.get("passed", 0) + counts.get("failed", 0), counts.get("ignored", 0))
    if found.ran is None:
        return
    for index, match in _matches(DENO_AT, lines):
        said = _after(lines, index, within=1)
        found.fail(match["file"].removeprefix("./"), match["name"],
                   said.removeprefix("error: ") if said and said.startswith("error: ") else None)


# --- Go -----------------------------------------------------------------------------------------

GO_RESULT = re.compile(r"^\s*--- (?P<what>PASS|FAIL|SKIP): (?P<name>\S+) \([\d.]+s\)$")
GO_STARTED = re.compile(r"^=== RUN\s+\S+$")
# What follows is said by this test: tests that run beside each other take turns.
GO_SPEAKING = re.compile(r"^=== (?:RUN|NAME|CONT)\s+(?P<name>\S+)$")
GO_PACKAGE = re.compile(r"^(?P<what>ok|FAIL)\s+(?P<package>\S+)\s+(?:[\d.]+s|\(cached\)|\[.+\])")
GO_SAID = re.compile(r"^\s+\S+\.go:\d+: (?P<said>.*)$")
# testify says what was wrong under the line that names the place.
TESTIFY_SAID = re.compile(r"^\s+Error:\s+(?P<said>\S.*)$")
GOTESTSUM_COUNT = re.compile(r"^DONE (?:\d+ runs, )?(?P<tests>\d+) tests?(?:, (?P<skipped>\d+) skipped)?\b")
GOTESTSUM_FAILED = re.compile(r"^=== FAIL: (?P<package>\S+) (?P<name>\S+) \([\d.]+s\)$")


def _parents(names: Iterable[str]) -> set[str]:
    """A Go test that failed because one within it did: only the one within says anything."""
    return {name.rpartition("/")[0] for name in names if "/" in name}


def _go_said(lines: Sequence[str], start: int, stop: int) -> str | None:
    """What a Go test said last between the lines: its logs come first, and what failed it ends it."""
    said = None
    for line in lines[start:stop]:
        match = TESTIFY_SAID.match(line)
        if match:
            return match["said"]
        match = GO_SAID.match(line)
        if match and match["said"].strip():
            said = match["said"]
    return said


def _go_ends(lines: Sequence[str]) -> list[int]:
    """For each line, the line that ends the output of the test it tells of."""
    ends, end = [0] * len(lines), len(lines)
    for index in range(len(lines) - 1, -1, -1):
        ends[index] = end
        line = lines[index]
        if GO_RESULT.match(line) or GO_STARTED.match(line) or GO_PACKAGE.match(line) or line.startswith(("=== ", "DONE ")):
            end = index
    return ends


def _go(lines: Sequence[str], found: Found) -> None:
    ends: list[int] = []
    done = [match for _, match in _matches(GOTESTSUM_COUNT, lines)]
    if done:
        for match in done:
            skipped = int(match["skipped"] or 0)
            found.count(int(match["tests"]) - skipped, skipped)
        failed = [(index, match) for index, match in _matches(GOTESTSUM_FAILED, lines)]
        parents = {(match["package"], parent) for _, match in failed for parent in _parents([match["name"]])}
        for index, match in failed:
            if (match["package"], match["name"]) not in parents:
                ends = ends or _go_ends(lines)
                found.fail(match["package"], match["name"], _go_said(lines, index + 1, ends[index]))
        return
    # Without -v only what failed is named: how many ran is not said.
    verbose = any(GO_STARTED.match(line) for line in lines)
    said_by: dict[str, str] = {}
    settled: set[str] = set()
    waiting: dict[str, str | None] = {}
    running = ""
    for index, line in enumerate(lines):
        speaking, wrong = GO_SPEAKING.match(line), TESTIFY_SAID.match(line)
        result, package, said = GO_RESULT.match(line), GO_PACKAGE.match(line), GO_SAID.match(line)
        if speaking:
            running = speaking["name"]
        elif result:
            if verbose:
                found.count(0, 1) if result["what"] == "SKIP" else found.count(1)
            if result["what"] == "FAIL":
                ends = ends or _go_ends(lines)
                waiting[result["name"]] = _go_said(lines, index + 1, ends[index]) or said_by.get(result["name"])
        elif running and wrong:
            said_by[running] = wrong["said"]
            settled.add(running)
        elif running and said and said["said"].strip() and running not in settled:
            said_by[running] = said["said"]
        elif package:
            parents = _parents(waiting)
            for name, message in waiting.items():
                if name not in parents:
                    found.fail(package["package"], name, message)
            waiting, said_by, running = {}, {}, ""
            settled.clear()


# --- Rust ---------------------------------------------------------------------------------------

NEXTEST_COUNT = re.compile(r"^\s*Summary \[\s*[\d.]+s\] (?P<ran>\d+)(?:/\d+)? tests? run: ")
NEXTEST_FAILED = re.compile(
    r"^\s*(?:TRY \d+ )?(?:FAIL|TIMEOUT|ABORT|SIG[A-Z]+|LEAK-FAIL) \[[> ]*[\d.]+s\] (?:\(\s*\d+/\d+\) )?(?P<binary>\S+) "
    r"(?P<name>\S+)$")
CARGO_COUNT = re.compile(r"^test result: \w+\. (?P<passed>\d+) passed; (?P<failed>\d+) failed; (?P<ignored>\d+) ignored;")
CARGO_BINARY = re.compile(r"^\s+(?:Running (?:unittests )?(?P<file>\S+) \(|(?P<docs>Doc-tests \S+)$)")
CARGO_FAILED = re.compile(r"^test (?P<name>\S.*?) \.\.\. FAILED$")
CARGO_SAID = re.compile(r"^---- (?P<name>\S.*?) stdout ----$")
PANICKED = re.compile(r"^thread '.*' (?:\(\d+\) )?panicked at ")


def _rust(lines: Sequence[str], found: Found) -> None:
    summaries = [match for _, match in _matches(NEXTEST_COUNT, lines)]
    if summaries:
        # Each test's own output holds a `test result:` line. Those nextest skipped are mostly ones a filter left out.
        for match in summaries:
            found.count(match["ran"])
        for index, match in _matches(NEXTEST_FAILED, lines):
            panicked = next((at for at in range(index + 1, min(index + 30, len(lines)))
                             if PANICKED.match(lines[at].strip())), None)
            found.fail(match["binary"], match["name"], None if panicked is None else _after(lines, panicked))
        return
    binary = ""
    failed: list[tuple[str, str]] = []
    for index, line in enumerate(lines):
        named, count = CARGO_BINARY.match(line), CARGO_COUNT.match(line)
        test, said = CARGO_FAILED.match(line), CARGO_SAID.match(line)
        if named:
            binary = named["file"] or named["docs"]
        elif test:
            failed.append((binary, test["name"]))
            found.fail(binary or "tests", test["name"])
        elif said:
            panicked = next((at for at in range(index + 1, min(index + 12, len(lines)))
                             if PANICKED.match(lines[at])), None)
            holder = next((where for where, name in failed if name == said["name"]), binary)
            if panicked is not None:
                found.fail(holder or "tests", said["name"], _after(lines, panicked))
        elif count:
            found.count(int(count["passed"]) + int(count["failed"]), count["ignored"])


# --- JVM, .NET ----------------------------------------------------------------------------------

# Surefire prints one such line a class, with the time it took, and one a module, without.
SUREFIRE_COUNT = re.compile(
    r"^(?:\[\w+\] )?Tests run: (?P<run>\d+), Failures: \d+, Errors: \d+, Skipped: (?P<skipped>\d+)$")
SUREFIRE_SECTION = re.compile(r"^\[ERROR\] (?P<what>Failures|Errors): $|^\[ERROR\] (?P<bare>Failures|Errors):$")
SUREFIRE_FAILED = re.compile(r"^\[ERROR\] {3}(?P<holder>[\w$]+)\.(?P<name>[^:\s]+)(?::\d+)?(?:->\S+)?[ :»]+(?P<said>.*)$")


def _surefire(lines: Sequence[str], found: Found) -> None:
    kind = ""
    for line in lines:
        section, failed, count = SUREFIRE_SECTION.match(line), SUREFIRE_FAILED.match(line), SUREFIRE_COUNT.match(line)
        if section:
            kind = "failed" if (section["what"] or section["bare"]) == "Failures" else "error"
        elif failed and kind:
            found.fail(failed["holder"], failed["name"], failed["said"], kind)
        elif count:
            kind = ""
            found.count(int(count["run"]) - int(count["skipped"]), count["skipped"])


GRADLE_COUNT = re.compile(r"^(?P<ran>\d+) tests? completed(?:, \d+ failed)?(?:, (?P<skipped>\d+) skipped)?$")
GRADLE_TASK = re.compile(r"^> Task :\S+")
# One line per test, where the build file asks for the event: `testLogging { events("passed", "skipped") }`.
GRADLE_EVENT = re.compile(r"^\S.* > .+ (?P<result>PASSED|SKIPPED|FAILED)$")
GRADLE_FAILED = re.compile(r"^(?P<holder>[\w.$]+) > (?P<name>.+) FAILED$")


def _gradle(lines: Sequence[str], found: Found) -> None:
    # A task's tests are counted in one line when one of them failed, and otherwise by its events alone.
    tasks = [index for index, _ in _matches(GRADLE_TASK, lines)]
    for start, end in zip([0, *tasks], [*tasks, len(lines)], strict=True):
        counted = [match for _, match in _matches(GRADLE_COUNT, lines[start:end])]
        for match in counted:
            skipped = int(match["skipped"] or 0)
            found.count(int(match["ran"]) - skipped, skipped)
        events = [match["result"] for _, match in _matches(GRADLE_EVENT, lines[start:end])]
        if "PASSED" in events and tasks and not counted:
            found.count(len(events) - events.count("SKIPPED"), events.count("SKIPPED"))
    for index, match in _matches(GRADLE_FAILED, lines):
        found.fail(match["holder"], match["name"], _after(lines, index))


DOTNET_COUNT = re.compile(
    r"^(?:Passed|Failed|Skipped)!\s+- Failed:\s+(?P<failed>\d+), Passed:\s+(?P<passed>\d+), Skipped:\s+(?P<skipped>\d+),")
DOTNET_FAILED = re.compile(r"^ {2}Failed (?P<holder>[\w.+`]+)\.(?P<name>[^.(\s]+(?:\(.*\))?) \[[^\]]+\]$")

# Microsoft.Testing.Platform, which the newer runners are built on, says the same in other words.
PLATFORM_SUMMARY = re.compile(r"^Test run summary: ")
PLATFORM_COUNT = re.compile(r"^ {2}(?P<what>total|failed|succeeded|skipped): (?P<number>\d+)$")
PLATFORM_FAILED = re.compile(r"^failed (?P<holder>[\w.+`]+)\.(?P<name>[^.(\s]+(?:\(.*\))?) \([\d.a-z ]+\)$")


def _dotnet(lines: Sequence[str], found: Found) -> None:
    for _, match in _matches(DOTNET_COUNT, lines):
        found.count(int(match["failed"]) + int(match["passed"]), match["skipped"])
    for index, match in _matches(DOTNET_FAILED, lines):
        said = _after(lines, index)
        found.fail(match["holder"], match["name"], _after(lines, index + 1) if said == "Error Message:" else said)
    summaries = [index for index, _ in _matches(PLATFORM_SUMMARY, lines)]
    for index in summaries:
        counts = {match["what"]: int(match["number"]) for _, match in _matches(PLATFORM_COUNT, lines[index + 1:index + 6])}
        if "total" in counts:
            found.count(counts["total"] - counts.get("skipped", 0), counts.get("skipped", 0))
    for index, match in _matches(PLATFORM_FAILED, lines) if summaries else ():
        found.fail(match["holder"], match["name"], _after(lines, index))


# --- Ruby, PHP, Elixir ----------------------------------------------------------------------------

# test-queue's summary: a line for each worker, with the one the worker ended on.
QUEUE_WORKER = re.compile(r"^\s*\[\s*\d+\]\s+(?P<said>\d+ .+?)\s+\d+ suites in [\d.]+s\b")


def _ruby_counts(count: re.Pattern[str], lines: Sequence[str]) -> Iterator[re.Match[str]]:
    """What each process counted, once. parallel_tests prints them all, then their sum above "Took 3 seconds";
    test-queue prints a worker's own line only when it failed, and every worker's in its summary."""
    printed: Counter[str] = Counter()
    for index, match in _matches(count, lines):
        if not (_after(lines, index) or "").startswith("Took "):
            printed[match[0]] += 1
            yield match
    for _, worker in _matches(QUEUE_WORKER, lines):
        match = count.match(worker["said"])
        if match and printed[match[0]]:
            printed[match[0]] -= 1
        elif match:
            yield match


RSPEC_COUNT = re.compile(r"^(?P<ran>\d+) examples?, (?P<rest>\d+ (?:failures?|pending)\b.*)$")
RSPEC_FAILED = re.compile(r"^rspec '?(?P<file>[^'\s]+?)(?::\d+|\[[\d:,]+\])'? # (?P<name>.+)$")
RSPEC_DETAIL = re.compile(r"^ {2}\d+\) (?P<name>\S.*)$")


def _rspec(lines: Sequence[str], found: Found) -> None:
    for match in _ruby_counts(RSPEC_COUNT, lines):
        pending = _numbers(match["rest"]).get("pending", 0)
        found.count(int(match["ran"]) - pending, pending)
    if found.ran is None:
        return
    said: dict[str, str | None] = {}
    for index, match in _matches(RSPEC_DETAIL, lines):
        reason = _after(lines, index)
        if reason and reason.startswith("Failure/Error:"):
            reason = _after(lines, index + 1, within=8) or reason
        said[match["name"]] = reason
    for _, match in _matches(RSPEC_FAILED, lines):
        found.fail(match["file"].removeprefix("./"), match["name"], said.get(match["name"]))


MINITEST_COUNT = re.compile(
    r"^(?P<ran>\d+) (?:runs|tests), \d+ assertions, \d+ failures, \d+ errors, (?P<skipped>\d+) skips$")
MINITEST_FAILED = re.compile(r"^(?P<holder>[\w:]+)#(?P<name>test_\S+?)(?: \[(?P<file>.+):\d+\])?:$")


def _minitest(lines: Sequence[str], found: Found) -> None:
    for match in _ruby_counts(MINITEST_COUNT, lines):
        found.count(int(match["ran"]) - int(match["skipped"]), match["skipped"])
    if found.ran is None:
        return
    for index, match in _matches(MINITEST_FAILED, lines):
        heading = lines[index - 1].strip() if index else ""
        if not heading.endswith("Skipped:"):
            found.fail(match["file"] or match["holder"], match["name"], _after(lines, index),
                       "error" if heading.endswith("Error:") else "failed")


TESTUNIT_COUNT = re.compile(
    r"^(?P<ran>\d+) tests, \d+ assertions, \d+ failures, \d+ errors, (?P<pending>\d+) pendings, (?P<omitted>\d+) omissions, ")
TESTUNIT_FAILED = re.compile(r"^(?P<kind>Failure|Error): (?P<name>\S.*?)\((?P<holder>[\w:]+)\)(?:: (?P<said>.+))?$")
# Under the name: where it failed, and the lines of the test around it.
TESTUNIT_SOURCE = re.compile(r"^(?:\S+:\d+:in |\s*(?:=>)?\s*\d+: )")


def _testunit(lines: Sequence[str], found: Found) -> None:
    counts = [match for _, match in _matches(TESTUNIT_COUNT, lines)]
    for match in counts:
        skipped = int(match["pending"]) + int(match["omitted"])
        found.count(int(match["ran"]) - skipped, skipped)
    for index, match in _matches(TESTUNIT_FAILED, lines) if counts else ():
        said = match["said"] or next(
            (line.strip() for line in lines[index + 1:index + 30] if line.strip() and not TESTUNIT_SOURCE.match(line)), None)
        found.fail(match["holder"], match["name"], said, "error" if match["kind"] == "Error" else "failed")


PHPUNIT_PASSED = re.compile(r"^OK \((?P<ran>\d+) tests?, \d+ assertions?\)$")
PHPUNIT_COUNT = re.compile(r"^Tests: (?P<ran>\d+), Assertions: \d+(?P<rest>.*)\.$")
PHPUNIT_SECTION = re.compile(r"^There (?:was|were) \d+ (?P<what>\w+(?: \w+)*):$")
PHPUNIT_FAILED = re.compile(r"^\d+\) (?P<holder>[\w\\]+)::(?P<name>\S.*)$")


def _phpunit(lines: Sequence[str], found: Found) -> None:
    kind = ""
    for index, line in enumerate(lines):
        passed, count = PHPUNIT_PASSED.match(line), PHPUNIT_COUNT.match(line)
        section, failed = PHPUNIT_SECTION.match(line), PHPUNIT_FAILED.match(line)
        if passed:
            found.count(passed["ran"])
        elif count:
            left_out = sum(int(number) for number in re.findall(r"(?:Skipped|Incomplete): (\d+)", count["rest"]))
            found.count(int(count["ran"]) - left_out, left_out)
            kind = ""
        elif section:
            kind = {"failure": "failed", "failures": "failed", "error": "error", "errors": "error"}.get(
                section["what"], "")
        elif failed and kind:
            found.fail(failed["holder"], failed["name"], _after(lines, index), kind)


PEST_COUNT = re.compile(r"^\s+Tests: {4}(?P<counts>\d+ [a-z]+(?:, \d+ [a-z]+)*)(?: \(\d+ assertions?\))?$")
PEST_FAILED = re.compile(r"^\s+FAILED\s+(?P<holder>[\w\\]+) > (?P<name>.+)$")
PEST_LEFT_OUT = ("skipped", "todo", "todos", "incomplete")


def _pest(lines: Sequence[str], found: Found) -> None:
    waiting: list[tuple[str, str, str | None]] = []
    for index, line in enumerate(lines):
        failed, count = PEST_FAILED.match(line), PEST_COUNT.match(line)
        if failed:
            waiting.append((failed["holder"], failed["name"].replace("`", "").replace(" → ", " > "),
                            _after(lines, index)))
        elif count:
            counts = _numbers(count["counts"])
            left_out = sum(counts.get(what, 0) for what in PEST_LEFT_OUT)
            found.count(sum(counts.values()) - left_out, left_out)
    if found.ran is not None:
        for holder, name, said in waiting:
            found.fail(holder, name, said)


# ExUnit's last line, and what Bats prints to a terminal: `3 tests, 1 failure, 1 skipped`.
PLAIN_COUNT = re.compile(
    r"^(?:(?P<doctests>\d+) doctests?, )?(?P<ran>\d+) tests?, \d+ failures?(?P<rest>(?:, \d+ [a-z ]+)*)$")
# The same from Elixir 1.20: `Result: 1/2 passed, 1 skipped`, `Result: 118 passed (7 doctests, 111 tests)`.
EXUNIT_RESULT = re.compile(
    r"^Result: (?P<passed>\d+)(?:/(?P<ran>\d+))? passed(?: \([^)]*\))?(?P<rest>(?:, \d+ [a-z]+)*)$")
EXUNIT_FAILED = re.compile(r"^ {2}\d+\) test (?P<name>.+) \((?P<holder>[\w.]+)\)$")


def _exunit(lines: Sequence[str], found: Found) -> None:
    for _, match in _matches(PLAIN_COUNT, lines):
        # What a tag excluded is not among the tests counted; what was skipped is.
        skipped = _numbers(match["rest"]).get("skipped", 0)
        found.count(int(match["doctests"] or 0) + int(match["ran"]) - skipped, skipped)
    for _, match in _matches(EXUNIT_RESULT, lines):
        found.count(match["ran"] or match["passed"], _numbers(match["rest"]).get("skipped", 0))
    for index, match in _matches(EXUNIT_FAILED, lines):
        where = re.match(r"^(?P<file>\S+):\d+$", _after(lines, index) or "")
        found.fail(where["file"] if where else match["holder"], match["name"], _after(lines, index + 1))


# --- Swift --------------------------------------------------------------------------------------

# `swift test` runs XCTest's tests, then Swift Testing's, and each says how many ran. XCTest repeats its count for each
# suite: the outermost holds them all.
XCTEST_ALL = re.compile(r"^Test Suite '(?:All|Selected) tests' (?:passed|failed) at ")
XCTEST_COUNT = re.compile(r"^\s*Executed (?P<ran>\d+) tests?, with (?:(?P<skipped>\d+) tests? skipped and )?\d+ failures?")
XCTEST_CASE = r"(?:-\[(?P<holder>[\w.]+) (?P<name>\w+)\]|(?P<holder2>[\w.]+)\.(?P<name2>\w+))"
XCTEST_FAILED = re.compile(rf"^Test Case '{XCTEST_CASE}' failed \(")
XCTEST_ERROR = re.compile(rf"^\S.*?:\d+: error: {XCTEST_CASE} : (?P<message>.*)$")
# What stands before each line is a symbol: another one on each system, and of the user's choice.
SWIFT_COUNT = re.compile(r"^\S+\s+Test run with (?P<tests>\d+) tests?(?: in \d+ suites?)? (?:passed|failed) after ")
SWIFT_SKIPPED = re.compile(r"^\S+\s+Test (?:\".*\"|\S+\(.*\)) skipped(?::|\.|$)")
SWIFT_ISSUE = re.compile(
    r"^\S+\s+Test (?P<name>\".*?\"|\S+\(.*?\)) recorded an issue (?:.* )?at (?P<file>\S+?):\d+:\d+: (?P<message>.*)$")
SWIFT_FAILED = re.compile(r"^\S+\s+Test (?P<name>\".*\"|\S+\(.*?\)) (?:with \d+ test cases? )?failed after ")


def _swift(lines: Sequence[str], found: Found) -> None:
    for index, _ in _matches(XCTEST_ALL, lines):
        match = XCTEST_COUNT.match(lines[index + 1]) if index + 1 < len(lines) else None
        if match and int(match["ran"]):
            skipped = int(match["skipped"] or 0)
            found.count(int(match["ran"]) - skipped, skipped)
    said: dict[tuple[str, str], str] = {}
    for _, match in _matches(XCTEST_ERROR, lines):
        said.setdefault((match["holder"] or match["holder2"], match["name"] or match["name2"]), match["message"])
    for _, match in _matches(XCTEST_FAILED, lines):
        case = match["holder"] or match["holder2"], match["name"] or match["name2"]
        found.fail(*case, said.get(case))
    passed_over = sum(1 for _ in _matches(SWIFT_SKIPPED, lines))
    for _, match in _matches(SWIFT_COUNT, lines):
        skipped = min(passed_over, int(match["tests"]))
        passed_over -= skipped
        found.count(int(match["tests"]) - skipped, skipped)
    issues: dict[str, re.Match[str]] = {}
    for _, match in _matches(SWIFT_ISSUE, lines):
        issues.setdefault(match["name"], match)
    for _, match in _matches(SWIFT_FAILED, lines):
        issue = issues.get(match["name"])
        name = match["name"].strip('"')
        found.fail(issue["file"] if issue else "swift test", name, issue["message"] if issue else None)


# --- shell, policy ------------------------------------------------------------------------------

TAP_PLAN = re.compile(r"^1\.\.(?P<planned>\d+)(?: #.*)?$")
TAP_LINE = re.compile(r"^(?P<what>ok|not ok) (?P<number>\d+)(?: -)?(?: (?P<name>.*?))?(?: # (?P<directive>(?i:skip|todo)).*)?$")


def _tap(lines: Sequence[str], found: Found) -> None:
    """Bats and any other tool that prints TAP; node:test's own counts are read by its reader."""
    if any(NODE_COUNT.match(line) for line in lines) or not any(TAP_PLAN.match(line) for line in lines):
        return
    for index, match in _matches(TAP_LINE, lines):
        if match["directive"]:
            found.count(0, 1)
            continue
        found.count(1)
        if match["what"] == "not ok":
            said = _after(lines, index, within=1)
            found.fail(match["name"] or f"test {match['number']}",
                       message=said.lstrip("# ") if said and said.startswith("#") else None)


TERRAFORM_COUNT = re.compile(
    r"^(?:Success|Failure)! (?P<passed>\d+) passed, (?P<failed>\d+) failed(?:, (?P<skipped>\d+) skipped)?\.$")
TERRAFORM_FILE = re.compile(r"^(?P<file>\S+\.(?:tf|tofu)test\.hcl)\.\.\. ")
TERRAFORM_FAILED = re.compile(r'^\s+run "(?P<name>[^"]+)"\.\.\. fail$')


def _terraform(lines: Sequence[str], found: Found) -> None:
    file = ""
    for index, line in enumerate(lines):
        named, failed, count = TERRAFORM_FILE.match(line), TERRAFORM_FAILED.match(line), TERRAFORM_COUNT.match(line)
        if named:
            file = named["file"]
        elif failed:
            found.fail(file or "run", failed["name"], _after(lines, index))
        elif count:
            found.count(int(count["passed"]) + int(count["failed"]), count["skipped"])


OPA_COUNT = re.compile(r"^(?P<what>PASS|FAIL|ERROR|SKIPPED): (?P<number>\d+)/\d+$")
OPA_FAILED = re.compile(r"^(?P<holder>data\.\S+)\.(?P<name>[^.\s]+): (?P<what>FAIL|ERROR) \(")
# `conftest verify` runs a policy's tests, and says how many it skipped. `conftest test` holds files to the policy, which
# is no test of it, and says nothing of skipped ones.
CONFTEST_COUNT = re.compile(
    r"^\d+ tests?, (?P<passed>\d+) passed, \d+ warnings?, (?P<failed>\d+) failures?, \d+ exceptions?, "
    r"(?P<skipped>\d+) skipped$")
CONFTEST_FAILED = re.compile(r"^FAIL - \S+\.rego - +- (?P<holder>data\.\S+)\.(?P<name>[^.\s]+)$")


def _opa(lines: Sequence[str], found: Found) -> None:
    for _, match in _matches(OPA_COUNT, lines):
        found.count(0, match["number"]) if match["what"] == "SKIPPED" else found.count(match["number"])
    for _, match in _matches(OPA_FAILED, lines):
        found.fail(match["holder"], match["name"], kind="failed" if match["what"] == "FAIL" else "error")
    for _, match in _matches(CONFTEST_COUNT, lines):
        found.count(int(match["passed"]) + int(match["failed"]), match["skipped"])
    for _, match in _matches(CONFTEST_FAILED, lines):
        found.fail(match["holder"], match["name"])


READERS: tuple[Reader, ...] = (
    _pytest, _unittest, _vitest, _jest, _playwright, _mocha, _node, _bun, _deno, _go, _rust, _surefire, _gradle, _dotnet,
    _rspec, _minitest, _testunit, _phpunit, _pest, _exunit, _swift, _tap, _terraform, _opa,
)
