#!/usr/bin/env python3
# /// script
# requires-python = ">=3.11"
# dependencies = ["PyYAML>=6,<7"]
# ///
"""Fail when a GitHub Actions step has no name, or its name does not start with a verb from the step verb dictionary.

Part of the ci-timing Agent Skill (https://github.com/musher-dev/sdk-agent-skills,
MIT). Copy it beside step-verbs.json.

A CI timing report can only read a step's phase from its name: the jobs API
returns each step's name, number, status and times, and nothing else from the
workflow file. So every step needs a name, and the name must start with a verb
the dictionary maps to a phase. This checks every step of every workflow in
.github/workflows/ and every composite action under .github/actions/ (and an
action.yml at the root):

- a step with no ``name:`` fails, whether it ``uses:`` an action or ``run:``s
  a command;
- a name built from an expression (``${{ ... }}``) is skipped, because only
  the run knows what it renders to;
- a name must start with a verb from step-verbs.json, written as the
  dictionary writes it (sentence case), followed by a space, a comma or
  nothing; the longest verb wins, so "Check out the repository" is setup;
- a name starting with a rejected verb (Run, Do, Execute, Perform) fails with
  advice to name what the step does.

It needs PyYAML, because a workflow is YAML and a hand-rolled reader would
misread anchors, block scalars and flow mappings. With uv, ``uv run --script
check_step_names.py`` installs it from the header above; otherwise install
``PyYAML>=6,<7`` into the environment that runs this. Python 3.11 or later.

Usage:
    python3 check_step_names.py [--root .] [--verbs step-verbs.json]

Exits 1 with one line per finding (a GitHub ``::error`` annotation when run in
Actions), 2 when the dictionary or a file cannot be read, 0 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover - the message is the point
    sys.exit(
        "check_step_names: needs PyYAML (pip install 'PyYAML>=6,<7', or run it with `uv run --script`)"
    )

HERE = Path(__file__).resolve().parent


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    message: str


class LineLoader(yaml.SafeLoader):
    """A safe loader that records each mapping's line, so a finding can point at its step."""


def _mapping_with_line(loader: LineLoader, node: yaml.MappingNode) -> dict[object, object]:
    mapping = loader.construct_mapping(node, deep=True)
    mapping["__line__"] = node.start_mark.line + 1
    return mapping


LineLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping_with_line)


@dataclass(frozen=True)
class Dictionary:
    verbs: dict[str, str]
    rejected: tuple[str, ...]

    @classmethod
    def load(cls, path: Path) -> Dictionary:
        data = json.loads(path.read_text(encoding="utf-8"))
        verbs = data.get("verbs") if isinstance(data, dict) else None
        if not isinstance(verbs, dict) or not all(isinstance(v, str) for v in verbs.values()):
            raise ValueError(f"{path} has no `verbs` object of verb to phase")
        return cls({str(verb): phase for verb, phase in verbs.items()}, tuple(data.get("rejected") or ()))

    @staticmethod
    def _starts(name: str, verb: str) -> bool:
        return name == verb or name.startswith((f"{verb} ", f"{verb},"))

    def verb(self, name: str) -> str | None:
        """The longest verb the name starts with, as the dictionary writes it."""
        matches = [verb for verb in self.verbs if self._starts(name, verb)]
        return max(matches, key=len) if matches else None

    def advice(self, name: str) -> str:
        lowered = name.lower()
        near = [verb for verb in self.verbs if self._starts(lowered, verb.lower())]
        if near:
            verb = max(near, key=len)
            return f"which starts with {name[: len(verb)]!r} in place of {verb!r}; write it as {verb + name[len(verb):]!r}"
        first = name.split(maxsplit=1)[0].rstrip(",") if name.strip() else ""
        if first.lower() in {verb.lower() for verb in self.rejected}:
            return (
                f"but {first!r} says nothing about what the step does, so no phase can be read from it; "
                "start with the verb for what it does, such as 'Test the shard under branch coverage'"
            )
        return (
            f"which does not start with a step verb; start it with one of {', '.join(sorted(self.verbs))}, "
            "or add the verb to step-verbs.json under one phase"
        )


def _steps(document: object) -> list[tuple[str, int, dict[object, object]]]:
    """Each step of a workflow's jobs or a composite action, with a label for it."""
    if not isinstance(document, dict):
        return []
    found: list[tuple[str, int, dict[object, object]]] = []
    jobs = document.get("jobs")
    if isinstance(jobs, dict):
        for job_id, job in jobs.items():
            if job_id == "__line__" or not isinstance(job, dict):
                continue
            for index, step in enumerate(job.get("steps") or []):
                if isinstance(step, dict):
                    found.append((f"step {index + 1} of job {job_id!r}", index, step))
    runs = document.get("runs")
    if isinstance(runs, dict) and runs.get("using") == "composite":
        for index, step in enumerate(runs.get("steps") or []):
            if isinstance(step, dict):
                found.append((f"step {index + 1}", index, step))
    return found


def check_file(path: Path, root: Path, words: Dictionary) -> list[Finding]:
    where = path.relative_to(root).as_posix()
    document = yaml.load(path.read_text(encoding="utf-8"), Loader=LineLoader)  # noqa: S506 - SafeLoader subclass
    findings = []
    for label, _, step in _steps(document):
        line = int(step.get("__line__", 1))
        name = step.get("name")
        if not isinstance(name, str) or not name.strip():
            what = f"uses {str(step['uses']).split('@')[0]}" if "uses" in step else "runs a command"
            findings.append(
                Finding(where, line, f"{label} {what} but has no name, so its phase can't be read; add name: "
                        "starting with a step verb")  # fmt: skip
            )
            continue
        name = name.strip()
        if name.startswith("${{") or words.verb(name) is not None:
            continue
        findings.append(Finding(where, line, f"{label} is named {name!r}, {words.advice(name)}"))
    return findings


def files(root: Path) -> list[Path]:
    github = root / ".github"
    found = [*github.glob("workflows/*.yml"), *github.glob("workflows/*.yaml")]
    found += [*github.glob("actions/**/action.yml"), *github.glob("actions/**/action.yaml")]
    found += [path for path in (root / "action.yml", root / "action.yaml") if path.is_file()]
    return sorted(set(found))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=Path("."), help="the repository's root")
    parser.add_argument("--verbs", type=Path, default=HERE / "step-verbs.json", help="the step verb dictionary")
    args = parser.parse_args(argv)
    root = args.root.resolve()
    try:
        words = Dictionary.load(args.verbs)
        findings = [finding for path in files(root) for finding in check_file(path, root, words)]
    except (OSError, ValueError, yaml.YAMLError) as error:
        print(f"check_step_names: {error}", file=sys.stderr)
        return 2
    annotate = os.environ.get("GITHUB_ACTIONS") == "true"
    for finding in findings:
        if annotate:
            print(f"::error file={finding.path},line={finding.line},title=Step name::{finding.message}")
        else:
            print(f"{finding.path}:{finding.line}: {finding.message}")
    if findings:
        print(f"check_step_names: {len(findings)} steps to name or rename", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
