#!/usr/bin/env python3
"""Write the evals' MCP mocks from the committed snapshot of Musher's MCP contract.

    python3 scripts/gen_eval_mocks.py           # rewrite the generated files
    python3 scripts/gen_eval_mocks.py --check   # fail if any is missing or out of date

A case's mocks live in `plugins/musher/evals/**/mocks/musher/`. Only the
responses are written by hand, one per action, as `fixtures/<action>.json`.
From those and contracts/vendor/platform-api/contracts/mcp/tools.json this
writes:

- `<tool>.md` for each tool that runs one of those actions, which answers a
  call with `fixtures/<action>.json` for the action it names (a call to an
  action with no fixture comes back as a tool error);
- `describe_action.md` and a `fixtures/describe-<action>.json` for each of
  those actions, its parameters read from the action's line in the tool's
  description;
- `_tools.json`, those tools and `describe_action` as the contract lists them,
  so the model sees each tool's real description and input schema.

Any other `.md` or `describe-*.json` in the directory is removed, so a mock
cannot outlive the tool it stood for. Standard library only.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVALS = ROOT / "plugins/musher/evals"
CONTRACT = ROOT / "contracts/vendor/platform-api/contracts/mcp/tools.json"
DESCRIBE = "describe_action"
# One line of a tool description's "Actions:" list: `name(arguments) — title`.
_ACTION_LINE = re.compile(r"^([a-z0-9_]+)\((.*)\) — (.*)$", re.M)


def split_top(text: str) -> list[str]:
    """Split `a, b{c, d}, e?` on the commas outside braces."""
    parts, depth, current = [], 0, ""
    for char in text:
        if char == "," and depth == 0:
            parts.append(current.strip())
            current = ""
            continue
        depth += {"{": 1, "}": -1}.get(char, 0)
        current += char
    return [part for part in [*parts, current.strip()] if part]


def schema(arguments: str) -> dict:
    """A JSON schema for an action line's argument list: names only, `?` optional, `name{...}` an object."""
    properties: dict[str, dict] = {}
    required: list[str] = []
    for part in split_top(arguments):
        match = re.fullmatch(r"([A-Za-z0-9_]+)(\?)?(?:\{(.*)\})?(\?)?", part, re.S)
        if not match:
            raise SystemExit(f"gen_eval_mocks: can't read the argument {part!r}")
        name, optional, nested, optional_after = match.groups()
        properties[name] = schema(nested) if nested is not None else {}
        if not (optional or optional_after):
            required.append(name)
    result: dict = {"type": "object", "properties": properties}
    if required:
        result["required"] = required
    return result


def contract() -> tuple[dict[str, dict], dict[str, tuple[str, dict]]]:
    """The contract's tools by name, and each action's tool and description entry."""
    tools = {tool["name"]: tool for tool in json.loads(CONTRACT.read_text(encoding="utf-8"))["tools"]}
    actions: dict[str, tuple[str, dict]] = {}
    for name, tool in tools.items():
        lines = {match[0]: match[1:] for match in _ACTION_LINE.findall(tool["description"])}
        for entry in tool.get("x-musher", {}).get("actions", []):
            action = entry["operationId"]
            if action not in lines:
                raise SystemExit(f"gen_eval_mocks: `{name}` lists no line for its action `{action}`")
            arguments, title = lines[action]
            actions[action] = (name, {
                "action": action,
                "tool": name,
                "title": title,
                "params": schema(arguments),
            })
    return tools, actions


def dumps(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


def expected(mocks: Path, tools: dict[str, dict], actions: dict[str, tuple[str, dict]]) -> dict[Path, str]:
    """Every generated file of one mocks directory, and its content."""
    answered = sorted(path.stem for path in (mocks / "fixtures").glob("*.json") if not path.stem.startswith("describe-"))
    unknown = [action for action in answered if action not in actions]
    if unknown:
        raise SystemExit(f"gen_eval_mocks: {mocks.relative_to(ROOT)} has fixtures for {unknown}, "
                         "which are not actions in the contract")
    used = sorted({actions[action][0] for action in answered})
    files: dict[Path, str] = {}
    for name in used:
        files[mocks / f"{name}.md"] = "{{file:fixtures/{input.action}.json}}\n"
    files[mocks / f"{DESCRIBE}.md"] = "{{file:fixtures/describe-{input.action}.json}}\n"
    for action in answered:
        files[mocks / "fixtures" / f"describe-{action}.json"] = dumps(actions[action][1])
    listed = [{key: value for key, value in tools[name].items() if key != "x-musher"} for name in [*used, DESCRIBE]]
    files[mocks / "_tools.json"] = dumps({"tools": listed})
    return files


def main(argv: list[str]) -> int:
    check = "--check" in argv
    tools, actions = contract()
    problems: list[str] = []
    for mocks in sorted(EVALS.glob("**/mocks/musher")):
        files = expected(mocks, tools, actions)
        present = {*mocks.glob("*.md"), *mocks.glob("_tools.json"), *(mocks / "fixtures").glob("describe-*.json")}
        for path in sorted(present - files.keys()):
            if check:
                problems.append(f"{path.relative_to(ROOT)} is not generated from the contract; remove it")
            else:
                path.unlink()
        for path, content in sorted(files.items()):
            if path.exists() and path.read_text(encoding="utf-8") == content:
                continue
            if check:
                problems.append(f"{path.relative_to(ROOT)} is missing or out of date")
            else:
                path.write_text(content, encoding="utf-8")
    for problem in problems:
        print(f"gen_eval_mocks: {problem}; run `python3 scripts/gen_eval_mocks.py`", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
