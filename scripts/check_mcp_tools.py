#!/usr/bin/env python3
"""Check that every MCP tool and action the skill and its evals name is one Musher's MCP server publishes.

    python3 scripts/check_mcp_tools.py              # the docs site's list, or the snapshot when it can't be read
    python3 scripts/check_mcp_tools.py --snapshot   # the committed snapshot only

The server publishes outcome tools. Each runs several actions, named by API
operation id, and is called as `{action, params, idempotencyKey?}`.

The published list is https://docs.musher.dev/agents/tools.json: each tool
with the names of its actions. Every run checks against the snapshot committed
at contracts/vendor/platform-api/contracts/ (platform-api's MCP contract,
`mcp/tools.json`, checked against the sha256 its `release.json` records), so a run without the docs site still
gives one deterministic answer. When the docs site's list can be read, the run
checks against it too, and says when it differs from the snapshot. The eval
mocks are generated from the snapshot (scripts/gen_eval_mocks.py).

What fails:

- The server's one-line summary. SKILL.md and references/mcp.md quote it
  verbatim, and it must be the snapshot's `serverInfo.description` (and the
  published list's own summary, when it carries one).
- A `tool(action=name)` in SKILL.md, a reference or an eval, whose tool is not
  published or does not run that action.
- A backticked snake_case name that starts with a verb some tool or action
  starts with (`get_`, `list_`, `deploy_`, `read_`, ...). It must be a tool.
  An action named bare, the old per-operation tool name, must be written as
  `tool(action=name)`; anything else is not on the server. Field names such as
  `blueprint_id` start with no such verb and are skipped.
- references/mcp.md's Tools table must list every published tool, and no
  other. The snapshot also carries tools of features that aren't released, so
  it doesn't require a tool whose every action depends on a feature
  (`x-musher.actions[].offerings`); the docs site's list leaves the unreleased
  ones out, and requires the rest.
- The evals' mocks (`plugins/musher/evals/**/mocks/musher/`): each `<tool>.md`
  is a published tool, and each `fixtures/<action>.json` a published action.
  Each `mcp__plugin_musher_musher__<tool>` a grader names is a published tool,
  and an action its `input_match` names is one of that tool's actions.

Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = ROOT / "plugins/musher/skills/musher"
EVALS = ROOT / "plugins/musher/evals"
SNAPSHOT = ROOT / "contracts/vendor/platform-api/contracts"
# How Claude Code names the tools of the server the plugin's .mcp.json calls `musher`.
PREFIX = "mcp__plugin_musher_musher__"
PUBLISHED = "https://docs.musher.dev/agents/tools.json"
# Where the skill quotes the server's summary sentence.
SUMMARY_FILES = ("SKILL.md", "references/mcp.md")

Catalog = dict[str, set[str]]


def action_name(entry: object) -> str:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        for key in ("name", "action", "operationId"):
            if isinstance(entry.get(key), str):
                return entry[key]
    raise ValueError(f"an action entry has no name: {entry!r}")


def catalog(document: dict) -> tuple[Catalog, str | None]:
    """Each tool's action names, and the server's summary if the document carries one.

    Reads the docs site's list (`tools[].actions[]`, names or objects) and the
    contract (`tools[].x-musher.actions[].operationId`) alike.
    """
    tools: Catalog = {}
    for tool in document["tools"]:
        actions = tool.get("actions")
        if actions is None:
            actions = tool.get("x-musher", {}).get("actions", [])
        tools[tool["name"]] = {action_name(entry) for entry in actions}
    summary = document.get("summary") or document.get("description")
    if not summary and isinstance(document.get("serverInfo"), dict):
        summary = document["serverInfo"].get("description")
    return tools, summary


def feature_only(document: dict) -> set[str]:
    """The contract's tools whose every action depends on a feature an organization may not have."""
    return {tool["name"] for tool in document["tools"]
            if (actions := tool.get("x-musher", {}).get("actions", []))
            and all(entry.get("offerings") for entry in actions)}


def snapshot() -> tuple[Catalog, str, str, set[str]]:
    """The vendored contract, after checking it is the file its release record lists."""
    release = json.loads((SNAPSHOT / "release.json").read_text(encoding="utf-8"))
    recorded = {entry["path"]: entry["sha256"] for interface in release["interfaces"]
                for entry in interface["files"] if interface["id"] == "mcp-tools"}
    raw = (SNAPSHOT / "mcp/tools.json").read_bytes()
    if recorded.get("mcp/tools.json") != hashlib.sha256(raw).hexdigest():
        raise SystemExit(f"check_mcp_tools: {SNAPSHOT.relative_to(ROOT)}/mcp/tools.json is not the file release "
                         f"{release['tag']} records; restore it with `task deps:sync -- platform-api@{release['version']}`")
    document = json.loads(raw.decode("utf-8"))
    tools, summary = catalog(document)
    if not summary:
        raise SystemExit("check_mcp_tools: the snapshot has no serverInfo.description")
    return tools, summary, f"the snapshot of {release['repository']} {release['tag']}", feature_only(document)


def published() -> tuple[Catalog, str | None] | None:
    """The docs site's list, or None when it can't be read."""
    request = urllib.request.Request(PUBLISHED, headers={"User-Agent": "sdk-agent-skills-check"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (a fixed https URL)
            return catalog(json.loads(response.read().decode("utf-8")))
    except (urllib.error.URLError, TimeoutError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"check_mcp_tools: can't read {PUBLISHED} ({error}); checking against the snapshot only",
              file=sys.stderr)
        return None


_CALL = re.compile(r"\b([a-z]+(?:_[a-z0-9]+)+)\(action=([a-z0-9_]+)\)")
_BARE = re.compile(r"`([a-z]+(?:_[a-z0-9]+)+)`")


def name_problems(path: Path, text: str, tools: Catalog, source: str) -> list[str]:
    where = path.relative_to(ROOT)
    actions = {action: tool for tool, names in tools.items() for action in names}
    verbs = {name.split("_", 1)[0] for name in [*tools, *actions]}
    problems = []
    for tool, action in sorted(set(_CALL.findall(text))):
        if tool not in tools:
            problems.append(f"{where} calls `{tool}`, which is not a tool in {source}")
        elif action not in tools[tool]:
            home = f"; it is an action of `{actions[action]}`" if action in actions else ""
            problems.append(f"{where} calls `{tool}(action={action})`, but `{tool}` has no action `{action}`{home}")
    for name in sorted(set(_BARE.findall(text))):
        if name in tools or name.split("_", 1)[0] not in verbs:
            continue
        if name in actions:
            problems.append(f"{where} names the action `{name}` bare; write it as `{actions[name]}(action={name})`")
        else:
            problems.append(f"{where} names `{name}`, which is neither a tool nor an action in {source}")
    return problems


def tools_table_problems(tools: Catalog, source: str, optional: set[str] | frozenset[str]) -> list[str]:
    mcp = (SKILL_DIR / "references/mcp.md").read_text(encoding="utf-8")
    section = re.search(r"^## Tools\n(.*?)^## ", mcp, re.S | re.M)
    if not section:
        return ["references/mcp.md has no `## Tools` section"]
    listed = set(re.findall(r"^\| `([a-z_]+)` \|", section.group(1), re.M))
    return [
        *(f"references/mcp.md's Tools table lists `{name}`, which is not a tool in {source}"
          for name in sorted(listed - tools.keys())),
        *(f"references/mcp.md's Tools table is missing `{name}`, a tool in {source}"
          for name in sorted(tools.keys() - listed - optional)),
    ]


def summary_problems(summaries: list[tuple[str, str]]) -> list[str]:
    problems = []
    for name in SUMMARY_FILES:
        text = " ".join((SKILL_DIR / name).read_text(encoding="utf-8").split())
        for summary, source in summaries:
            if summary not in text:
                problems.append(f"{name} doesn't quote the server's summary from {source} verbatim: {summary!r}")
    return problems


def eval_problems(tools: Catalog, source: str) -> list[str]:
    problems: list[str] = []
    actions = {action for names in tools.values() for action in names}
    for mocks in sorted(EVALS.glob("**/mocks/musher")):
        where = mocks.relative_to(ROOT)
        for path in sorted(mocks.glob("*.md")):
            if not path.name.startswith("_") and path.stem not in tools:
                problems.append(f"{where}/{path.name} mocks `{path.stem}`, which is not a tool in {source}")
        for path in sorted((mocks / "fixtures").glob("*.json")):
            name = path.stem.removeprefix("describe-")
            if name not in actions:
                problems.append(f"{where}/fixtures/{path.name} answers `{name}`, which is not an action in {source}")
    for grader in sorted(EVALS.glob("**/graders/*.md")):
        text = grader.read_text(encoding="utf-8")
        named = set(re.findall(rf"{PREFIX}([a-z0-9_]+)", text))
        for name in sorted(named - tools.keys()):
            problems.append(f"{grader.relative_to(ROOT)} grades `{name}`, which is not a tool in {source}")
        match = re.search(r"^input_match: *(.+)$", text, re.M)
        matched = set(re.findall(r"[a-z][a-z0-9_]*", match.group(1))) & actions if match else set()
        for name in sorted(named & tools.keys()):
            for action in sorted(matched - tools[name]):
                problems.append(f"{grader.relative_to(ROOT)} matches action `{action}`, which `{name}` doesn't run")
    for path in sorted([*EVALS.glob("**/graders/*.md"), *EVALS.glob("**/prompt.md")]):
        problems += name_problems(path, path.read_text(encoding="utf-8"), tools, source)
    return problems


def check(tools: Catalog, source: str, optional: set[str] | frozenset[str] = frozenset()) -> list[str]:
    problems = []
    for path in sorted([SKILL_DIR / "SKILL.md", *(SKILL_DIR / "references").glob("*.md")]):
        problems += name_problems(path, path.read_text(encoding="utf-8"), tools, source)
    problems += tools_table_problems(tools, source, optional)
    problems += eval_problems(tools, source)
    return problems


def main(argv: list[str]) -> int:
    snap_tools, snap_summary, snap_source, snap_optional = snapshot()
    if len(snap_tools) < 5 or "describe_action" not in snap_tools:
        print(f"check_mcp_tools: {snap_source} has {len(snap_tools)} tools; has the contract changed?", file=sys.stderr)
        return 1

    problems = check(snap_tools, snap_source, snap_optional)
    summaries = [(snap_summary, snap_source)]

    live = None if "--snapshot" in argv else published()
    if live is not None:
        live_tools, live_summary = live
        if live_summary:
            summaries.append((live_summary, PUBLISHED))
        if live_tools != snap_tools:
            print(f"check_mcp_tools: {PUBLISHED} differs from {snap_source}; move the pin with `task deps:sync -- platform-api`",
                  file=sys.stderr)
            problems += check(live_tools, PUBLISHED)

    problems += summary_problems(summaries)
    for problem in problems:
        print(f"check_mcp_tools: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
