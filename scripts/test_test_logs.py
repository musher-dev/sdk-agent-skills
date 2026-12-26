#!/usr/bin/env python3
"""Tests of the ci-dashboard skill's reader of jobs' logs: what each test tool prints of its tests.

fixtures/test_logs/ holds what the tool named wrote, run in December 2026 over the same small suite: one test that passes, one
that fails (3 is not 4) and one that is skipped, and for some a file that does not load or a test that raises.
"""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins/ci-dashboard/skills/ci-dashboard/scripts"))
sys.dont_write_bytecode = True

import test_logs  # noqa: E402

LOGS = Path(__file__).resolve().parent / "fixtures" / "test_logs"
# The tool: how many ran, how many it skipped, and each failure.
SUITES = {
    "bats": (2, 1, [("rounds up", "failed", "(in test file calc.bats, line 2)")]),
    "bun": (2, 1, [("calc.test.ts::divide > rounds up", "failed", "expect(received).toBe(expected)")]),
    "cargo": (2, 1, [("src/lib.rs::tests::divide::rounds_up", "failed",
                      "assertion `left == right` failed: rounds up")]),
    # The tests of a policy; `conftest test`, which holds files to one, says nothing of skipped tests.
    "conftest": (3, 1, [("data.main::test_rounds_up", "failed", None)]),
    # pytest in a container of `docker compose up`.
    "compose": (2, 1, [("test_calc.py::test_rounds_up", "failed", "assert 3 == 4")]),
    "deno": (2, 1, [("calc_test.ts::rounds up", "failed", "Error: Values are not equal: 3 and 4")]),
    "dotnet": (2, 1, [("Calc.CalcTests::RoundsUp", "failed", "Assert.Equal() Failure: Values differ")]),
    "dotnet_platform": (2, 1, [("Calc.CalcTests::RoundsUp", "failed", "Assert.Equal() Failure: Values differ")]),
    "exunit_result": (2, 1, [("test/calc_test.exs::divide rounds up", "failed", "Assertion with == failed")]),
    "exunit": (2, 1, [("test/calc_test.exs::divide rounds up", "failed", "Assertion with == failed")]),
    # Without -v it names what failed, and says nothing of how many ran.
    "go": (None, None, [("example.com/calc::TestDivide/rounds_up", "failed", "got 3, want 4")]),
    "go_verbose": (4, 1, [("example.com/calc::TestDivide/rounds_up", "failed", "got 3, want 4")]),
    "gotestsum": (4, 1, [(".::TestDivide/rounds_up", "failed", "got 3, want 4")]),
    # Gradle prints where a test failed, and its message only in a report.
    "gradle": (3, 1, [("CalcTest::raises()", "failed", "java.lang.IllegalStateException at CalcTest.java:2"),
                      ("CalcTest::roundsUp()", "failed", "org.opentest4j.AssertionFailedError at CalcTest.java:2")]),
    # With its test logging on it names each test, so a build in which all passed can be counted.
    "gradle_events": (2, 1, []),
    "gradle_events_failed": (3, 1, [
        ("CalcTest::raises()", "failed", "java.lang.IllegalStateException at CalcTest.java:2"),
        ("CalcTest::roundsUp()", "failed", "org.opentest4j.AssertionFailedError at CalcTest.java:2")]),
    # `docker build` prints a failed step's last lines again: counted once.
    "image_build": (2, 1, [("test_unit.Calc::test_rounds", "failed", "AssertionError: 3 != 4")]),
    "jest": (2, 1, [("calc.test.js::divide > rounds up", "failed",
                     "expect(received).toBe(expected) // Object.is equality")]),
    "maven": (3, 1, [("CalcTest::roundsUp", "failed", "expected: <4> but was: <3>"),
                     ("CalcTest::raises", "error", "IllegalState no such number")]),
    "minitest": (2, 1, [("calc_test.rb::test_rounds_up", "failed", "Expected: 4")]),
    # Each process counts its own tests: parallel_tests adds them up in one more line, test-queue lists them again.
    "minitest_parallel": (8, 4, [("test/part3_test.rb::test_rounds_up", "failed", "Expected: 4")]),
    "minitest_queue": (8, 4, [("test/part3_test.rb::test_rounds_up", "failed", "Expected: 4")]),
    "mocha": (2, 1, [("divide::rounds up", "failed", "AssertionError [ERR_ASSERTION]: 3 == 4")]),
    # What nextest skipped is mostly what a filter left out: not counted.
    "nextest": (2, 0, [("calc::tests::divide::rounds_up", "failed", "assertion `left == right` failed: rounds up")]),
    "node": (2, 1, [("calc.test.mjs::rounds up", "failed", "AssertionError [ERR_ASSERTION]: 3 == 4")]),
    "node_tap": (2, 1, [("calc.test.mjs::rounds up", "failed", "3 == 4")]),
    "opa": (2, 1, [("data.calc_test::test_rounds_up", "failed", None)]),
    "pest": (2, 1, [("Tests\\CalcTest::divide > it rounds up", "failed", "Failed asserting that 3 is identical to 4.")]),
    "phpunit": (2, 1, [("CalcTest::testRoundsUp", "failed", "Failed asserting that 3 is identical to 4.")]),
    # Two projects, and in each a test that passed on its retry: it ran, and did not fail.
    "playwright": (6, 2, [("tests/calc.spec.ts::divide > rounds up", "failed",
                           "Error: expect(received).toBe(expected) // Object.is equality")]),
    # With failOnFlakyTests; the last line is the one GitHub adds.
    "playwright_flaky": (2, 1, [("tests/calc.spec.ts::divide > rounds up", "failed",
                                 "Passed on a retry: Error: expect(received).toBe(expected) // Object.is equality")]),
    "pytest": (2, 1, [("test_calc.py::TestDivide::test_rounds", "failed", "AssertionError: rounds up")]),
    "pytest_xdist": (2, 1, [("test_calc.py::TestDivide::test_rounds", "failed", "AssertionError: rounds up")]),
    "rspec": (2, 1, [("calc_spec.rb::divide rounds up", "failed", "expected: 4")]),
    "rspec_parallel": (8, 4, [("spec/part3_spec.rb::Part 3 rounds up", "failed", "expected: 4")]),
    "rspec_queue": (8, 4, [("spec/part3_spec.rb::Part 3 rounds up", "failed", "expected: 4")]),
    # XCTest and Swift Testing in one run, each with a test that passes, one that fails and one that is skipped.
    "swift": (4, 2, [
        ("OldTests::testRoundsUp", "failed", 'XCTAssertEqual failed: ("3") is not equal to ("4") -'),
        ("CalcTests.swift::rounds up", "failed", "Expectation failed: (half(7) → 3) == 4")]),
    "testunit": (11, 4, [("Part2Test::test_raises", "error", "RuntimeError: no such number"),
                         ("Part3Test::test_rounds_up", "failed", "<4> expected but was")]),
    "tofu": (2, 0, [("calc.tftest.hcl::rounds_up", "failed", "Error: Test assertion failed")]),
    "unittest": (3, 1, [("test_unit.Calc::test_raises", "error", "ValueError: no such number"),
                        ("test_unit.Calc::test_rounds", "failed", "AssertionError: 3 != 4")]),
    "vitest": (2, 1, [("broken.test.ts", "error",
                       "Error: Cannot find module './missing' imported from /home/runner/work/calc/calc/broken.test.ts"),
                      ("calc.test.ts::divide > rounds up", "failed",
                       "AssertionError: expected 3 to be 4 // Object.is equality")]),
    # The addon puts the browser after the project's name, and a link before the story's message.
    "vitest_storybook": (2, 1, [("src/calc.stories.ts::Rounds up", "failed",
                                 "expected '3' to be '4' // Object.is equality")]),
}


def on_github(text: str, prefix: str = "") -> str:
    """The text as a job's log holds it: a time before each line."""
    lines = [f"2026-12-24T12:14:47.1234567Z {prefix}{line}" for line in text.splitlines()]
    return "\ufeff" + "\r\n".join(lines) + "\r\n"


def seen(said: test_logs.LogTests) -> tuple[int | None, int | None, list[tuple[str, str, str | None]]]:
    return said.ran, said.skipped, [(failure.test_id, failure.kind, failure.message) for failure in said.failures]


class ToolTests(unittest.TestCase):
    def test_each_tool_says_what_failed_and_how_many_ran(self):
        self.assertEqual(sorted(path.stem for path in LOGS.glob("*.txt")), sorted(SUITES))
        for tool, expected in SUITES.items():
            text = (LOGS / f"{tool}.txt").read_text(encoding="utf-8")
            for where, log in (("printed", text), ("on GitHub", on_github(text)),
                               ("under Task", on_github(text, "[\x1b[34mapi:_tests\x1b[0m] ")),
                               ("under Turborepo", on_github(text, "@acme/web:test:unit: ")),
                               ("under pnpm", on_github(text, "packages/web test: ")),
                               ("in an image build", on_github(text, "#18 20.99 ")),
                               ("in a container", on_github(text, "test-1  | ")),
                               ("in a container's task", on_github(text, "\x1b[36mtest-1  | \x1b[0m[test:unit] ")),
                               ("in an image build's task", on_github(text, "[image:build] #18 20.99 [test:unit] "))):
                if tool in ("image_build", "compose") and where.startswith("in a"):
                    continue
                with self.subTest(tool=tool, where=where):
                    self.assertEqual(seen(test_logs.read(log)), expected)

    def test_a_long_log_tells_the_same_once_shortened(self):
        noise = b"".join(b'  + resource "thing" "n%d" { value = %d }\n' % (number, number) for number in range(400))
        for tool, expected in SUITES.items():
            log = noise + (LOGS / f"{tool}.txt").read_bytes() + b"\n" + noise
            chunks = [log[start:start + 500] for start in range(0, len(log), 500)]
            with self.subTest(tool), mock.patch.object(test_logs, "TAIL_BYTES", 1000):
                short = test_logs.shorten(chunks)
                self.assertLess(len(short), len(log) - len(noise))
                self.assertEqual(seen(test_logs.read(short.decode("utf-8", errors="replace"))), expected)
        self.assertEqual(test_logs.shorten([b"FAIL\n", b"a", b"b"]), b"FAIL\nab")

    def test_what_is_kept_of_a_log_is_limited(self):
        for line in (b"1 test failed\n", b"x" * 100, b"failed " * 20):
            with self.subTest(line), mock.patch.object(test_logs, "TAIL_BYTES", 1000), \
                    mock.patch.object(test_logs, "HEAD_BYTES", 2000):
                self.assertLess(len(test_logs.shorten([line] * 5000)), 5000)

    def test_the_tools_of_one_job_are_counted_together(self):
        text = "\n".join((LOGS / f"{tool}.txt").read_text(encoding="utf-8") for tool in ("pytest", "vitest", "tofu"))
        said = test_logs.read(text)
        self.assertEqual((said.ran, said.skipped, len(said.failures)), (6, 2, 4))


class PytestTests(unittest.TestCase):
    def test_failures_and_errors_once_each_and_nothing_outside_the_summary(self):
        task = "2026-11-28T08:41:55.8376013Z [\x1b[34mpytest\x1b[0m] "
        lines = [
            "2026-11-28T08:40:00.0000000Z [\x1b[34mpytest\x1b[0m] FAILED tests/unit/early.py::test - not a summary",
            task + "=========================== short test summary info ============================",
            task + "FAILED tests/unit/a.py::test_x[a b] - ValueError: boom",
            task + "ERROR tests/unit/b.py::test_y - fixture 'z' not found",
            task + "ERROR tests/unit/c.py",
            task + "FAILED tests/unit/a.py::test_x[a b] - ValueError: boom",
            task + "1 failed, 2 errors, 5078 passed, 6 skipped, 1 xfailed in 330.73s (0:05:30)",
            "2026-11-28T08:41:56.0000000Z FAILED tests/after/summary.py::test - not counted",
        ]
        self.assertEqual(seen(test_logs.read("\n".join(lines))), (5082, 6, [
            ("tests/unit/a.py::test_x[a b]", "failed", "ValueError: boom"),
            ("tests/unit/b.py::test_y", "error", "fixture 'z' not found"),
            ("tests/unit/c.py", "error", None),
        ]))

    def test_subtests_are_not_counted_beside_the_tests_that_hold_them(self):
        self.assertEqual(test_logs.read("== 61 passed, 6 subtests passed in 0.27s ==").ran, 61)

    def test_a_long_message_is_cut(self):
        (failure,) = test_logs.read("=== short test summary info ===\nFAILED tests/a.py::t - " + "x" * 1000).failures
        self.assertEqual(len(failure.message), test_logs.MESSAGE_LIMIT)


class GoTests(unittest.TestCase):
    def test_what_failed_a_test_is_what_it_said_last(self):
        text = ("=== RUN   TestA\n    a_test.go:8: starting\n    a_test.go:9: got 1, want 2\n--- FAIL: TestA (0.00s)\n"
                "=== RUN   TestB\n    b_test.go:5: \n        \tError Trace:\t/src/b_test.go:5\n"
                "        \tError:      \tNot equal: \n        \tTest:       \tTestB\n--- FAIL: TestB (0.00s)\n"
                "FAIL\nFAIL\texample.com/calc\t0.002s\n")
        self.assertEqual(seen(test_logs.read(text)), (2, 0, [
            ("example.com/calc::TestA", "failed", "got 1, want 2"), ("example.com/calc::TestB", "failed", "Not equal:")]))

    def test_without_v_the_same_follows_the_test_s_name(self):
        text = ("--- FAIL: TestA (0.00s)\n    a_test.go:8: starting\n    a_test.go:9: got 1, want 2\nFAIL\n"
                "FAIL\texample.com/calc\t0.002s\n")
        self.assertEqual(seen(test_logs.read(text)), (None, None, [("example.com/calc::TestA", "failed", "got 1, want 2")]))


class JavaScriptTests(unittest.TestCase):
    def test_merged_vitest_reports_are_not_counted_again(self):
        shard = " Test Files  2 passed (2)\n      Tests  40 passed | 2 skipped (42)\n   Duration  9s\n"
        merged = shard + "   Per blob  9s 8s\n"
        self.assertEqual((test_logs.read(shard + merged).ran, test_logs.read(shard + merged).skipped), (40, 2))
        self.assertIsNone(test_logs.read(merged).ran)

    def test_merged_playwright_reports_are_not_counted_again(self):
        shard = "Running 5 tests using 2 workers\n\n  5 passed (2.0s)\n"
        merge = "##[group]Run npx playwright merge-reports --reporter=list all\n" + shard
        self.assertEqual(test_logs.read(shard + merge).ran, 5)
        self.assertIsNone(test_logs.read(merge).ran)
        self.assertEqual(test_logs.read(merge + "##[group]Run npx playwright test\n" + shard).ran, 5)

    def test_a_flaky_playwright_test_is_named_only_where_it_failed_the_step(self):
        report = "  1 flaky\n    [web] › a.spec.ts:4:2 › one ─────\n  5 passed (2.0s)\n"
        failed = "##[error]Process completed with exit code 1.\n"
        self.assertEqual(seen(test_logs.read(report + "npm error code 1\n" + failed))[2],
                         [("a.spec.ts::one", "failed", "Passed on a retry")])
        for what, log in (("the step passed", report + "##[group]Run make lint\n" + failed),
                          ("something else ran after it", report + "a line\n" * 40 + failed),
                          ("the log ends", report)):
            with self.subTest(what):
                self.assertEqual(test_logs.read(log).failures, ())
        other = "  1 failed\n    [web] › b.spec.ts:9:2 › two ─────\n" + report
        self.assertEqual([failure.test_id for failure in test_logs.read(other + failed).failures], ["b.spec.ts::two"])

    def test_vitest_tests_that_failed_alike_share_the_message(self):
        text = (" FAIL   node  tests/(app)/a.test.ts > suite > one\n FAIL   node  tests/(app)/a.test.ts > suite > two\n"
                "AssertionError: no\n\n FAIL  |browser| tests/b.test.tsx > three\n\n Test Files  2 failed (2)\n")
        self.assertEqual(seen(test_logs.read(text))[2], [
            ("tests/(app)/a.test.ts::suite > one", "failed", "AssertionError: no"),
            ("tests/(app)/a.test.ts::suite > two", "failed", "AssertionError: no"),
            ("tests/b.test.tsx::three", "failed", None),
        ])


class OtherTests(unittest.TestCase):
    def test_xctest_on_a_mac_names_its_tests_another_way(self):
        text = ("/Users/runner/work/calc/OldTests.swift:5: error: -[CalcTests.OldTests testRoundsUp] : XCTAssertTrue failed\n"
                "Test Case '-[CalcTests.OldTests testRoundsUp]' failed (0.001 seconds).\n"
                "Test Suite 'Selected tests' failed at 2026-12-24 12:41:30.427.\n"
                "\t Executed 1 test, with 1 failure (0 unexpected) in 0.001 (0.002) seconds\n")
        self.assertEqual(seen(test_logs.read(text)), (1, 0, [
            ("CalcTests.OldTests::testRoundsUp", "failed", "XCTAssertTrue failed")]))

    def test_a_log_with_no_test_in_it_says_nothing(self):
        text = ("2026-11-28T08:41:55Z ruff: 3 errors\n2026-11-28T08:41:56Z error: Process completed with exit code 1.\n"
                "ok  \texample.com/calc\t0.002s\n12 files changed, 3 insertions(+)\nTests are skipped\n"
                "FAIL: 3 links are broken\n26 tests, 26 passed, 0 warnings, 0 failures, 0 exceptions\n")
        self.assertEqual(seen(test_logs.read(text)), (None, None, []))

    def test_each_surefire_module_is_counted_and_no_class(self):
        text = ("[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0, Time elapsed: 0.1 s -- in ATest\n"
                "[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n[WARNING] Tests run: 5, Failures: 0, Errors: 0, Skipped: 2\n")
        self.assertEqual((test_logs.read(text).ran, test_logs.read(text).skipped), (6, 2))

    def test_the_longest_log_is_read_in_a_few_seconds(self):
        line = "2026-12-24T12:14:47.1234567Z [vitest]  ✓  node  tests/unit/lib/contexts/list.test.ts (3 tests) 6ms\n"
        started = time.monotonic()
        test_logs.read(line * (2 * 1024 * 1024 // len(line)) + "x" * 200_000 + "\n" + "a-test:" * 20_000)
        self.assertLess(time.monotonic() - started, 15)


if __name__ == "__main__":
    unittest.main()
