#!/usr/bin/env python3
"""Check what the skills validator does not: each skill's size, its links, and that every manifest agrees.

    python3 scripts/check_skill.py

Every plugin is a directory `plugins/<name>/` with a `.claude-plugin/plugin.json`,
and every skill a directory `plugins/<name>/skills/<skill>/` with a SKILL.md.
For each skill:

- SKILL.md stays under 500 lines, and its description under 1024 characters.
- Every `references/<file>.md` the skill names exists, and every reference
  file is named by SKILL.md, so none is unreachable. The same holds for every
  file in its `scripts/` and `assets/`.
- A reference over 100 lines opens with a `## Contents` list that links every
  other `##` section, so a model that stops partway knows what the rest holds.
- Every `metadata` value is a string, as the Agent Skills specification
  defines it: one `key: value` line, with no nested mapping or list, and no
  value YAML would read as a number, a boolean or null.

Across the repository:

- version.txt, every plugin's Claude Code and Cursor versions and every
  skill's metadata.version are one version, and each metadata.version line
  carries the `x-release-please-version` comment that release-please raises it
  by. release-please's `extra-files` name every one of those files.
- Each plugin's name is its directory's. Both marketplaces list exactly the
  plugins in plugins/, each at its own directory.
- skills.sh.json lists exactly each plugin's `skills` directory.

For plugins/musher only (AGENTS.md: no prices in the text): the skill, its
references and its eval graders state no dollar amount in prose. The skill
tells the agent where to read the live figure. check_mcp_tools.py and
gen_eval_mocks.py hold that plugin's other checks.

Standard library only. `uvx skills-ref validate` checks the frontmatter itself.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ROOT / "plugins"
# The plugin whose skill must state no price (AGENTS.md); no other plugin quotes Musher's rates.
PRICED_PLUGIN = "musher"
VERSION_FILE = ROOT / "version.txt"
RELEASE_CONFIG = ROOT / ".github/release-please/config.json"
# The comment release-please's generic updater looks for on a line it updates.
RELEASE_MARKER = "x-release-please-version"


def frontmatter(text: str) -> str | None:
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    return match.group(1) if match else None


def folded(block: str, key: str) -> str:
    """The value of a top-level `key: >-` folded scalar, joined as YAML folds it."""
    match = re.search(rf"^{key}: >-\n((?:  .*\n?)+)", block, re.M)
    return " ".join(line.strip() for line in match.group(1).splitlines()) if match else ""


def without_comment(value: str) -> str:
    """A one-line YAML value without its trailing comment, such as release-please's marker."""
    quoted = re.match(r"""("(?:[^"\\]|\\.)*"|'(?:[^']|'')*')[ \t]*(?:#.*)?$""", value)
    if quoted:
        return quoted.group(1)
    return re.sub(r"(?:^|[ \t]+)#.*$", "", value)


def metadata_problems(block: str) -> list[str]:
    """Every `metadata` entry that is not a string, as the specification requires."""
    match = re.search(r"^metadata:[ \t]*(.*)\n((?:[ \t]+.*\n?)*)", block, re.M)
    if not match:
        return []
    if match.group(1).strip():
        return ["metadata is written inline; give each key its own `key: value` line with a string value"]
    problems = []
    for line in match.group(2).splitlines():
        entry = re.match(r"^  ([A-Za-z0-9_.-]+):[ \t]*(.*)$", line)
        if not entry:
            problems.append(f"metadata holds a nested value ({line.strip()!r}); every value must be a string")
            continue
        key, value = entry.groups()
        value = without_comment(value)
        if not value or value[0] in "{[|>&*":
            problems.append(f"metadata.{key} is not a one-line string")
        elif value[0] not in "'\"" and re.fullmatch(
            r"[-+]?(\d[\d_]*(\.\d*)?([eE][-+]?\d+)?|\.\d+|0x[0-9a-fA-F]+|\.inf|\.nan)"
            r"|true|false|yes|no|on|off|null|~",
            value,
            re.I,
        ):
            problems.append(f"metadata.{key} reads as a {value!r} that is not a string; quote it")
    return problems


def slug(heading: str) -> str:
    """The anchor GitHub gives a heading."""
    return re.sub(r"[^a-z0-9 _-]", "", heading.strip().lower()).replace(" ", "-")


def contents_problems(path: Path) -> list[str]:
    """A long reference must list each of its sections in a Contents block."""
    text = path.read_text(encoding="utf-8")
    if text.count("\n") <= 100:
        return []
    headings = re.findall(r"^## (.+)$", text, re.M)
    if "Contents" not in headings:
        return [f"{path.relative_to(ROOT)} is over 100 lines and has no `## Contents` list"]
    linked = set(re.findall(r"\]\(#([a-z0-9_-]+)\)", text))
    return [
        f"{path.relative_to(ROOT)}'s Contents list doesn't link `## {heading}`"
        for heading in headings
        if heading != "Contents" and slug(heading) not in linked
    ]


#: A dollar sign followed by a digit, outside code: a typed amount.
_AMOUNT = re.compile(r"\$(\d+(?:\.\d+)?)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_MOCK_NUMBER = re.compile(r"\d+\.\d+")


def mocked_amounts(path: Path) -> set[str]:
    """Figures an eval's own mocks return; its graders may quote them, exact or rounded."""
    mocks = path.parent.parent / "mocks"
    if path.parent.name != "graders" or not mocks.is_dir():
        return set()
    amounts = set()
    for mock in mocks.rglob("*"):
        if mock.is_file():
            for number in _MOCK_NUMBER.findall(mock.read_text(encoding="utf-8")):
                value = float(number)
                amounts.update(f"{value:.{places}f}" for places in range(0, 7))
                amounts.add(number.rstrip("0").rstrip("."))
    return amounts


def amount_problems(path: Path) -> list[str]:
    """Prose states no dollar amount; a shell `$1` inside code, or a grader quoting its eval's mock, is not one."""
    problems = []
    fenced = False
    mocked = mocked_amounts(path)
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        amounts = [] if fenced else _AMOUNT.findall(_INLINE_CODE.sub("", line))
        if any(amount not in mocked for amount in amounts):
            problems.append(
                f"{path.relative_to(ROOT)}:{number} states a dollar amount; say where the live figure is read"
            )
    return problems


def plugins() -> list[Path]:
    """Every plugin directory: one that holds a Claude Code manifest."""
    return sorted(path.parent.parent for path in PLUGINS.glob("*/.claude-plugin/plugin.json"))


def skills(plugin: Path) -> list[Path]:
    """Every skill directory of a plugin: one that holds a SKILL.md."""
    return sorted(path.parent for path in plugin.glob("skills/*/SKILL.md"))


def bundled_problems(skill_dir: Path, text: str, folder: str) -> list[str]:
    """Every file under `scripts/` or `assets/` is named in SKILL.md, and every one SKILL.md names exists."""
    where = skill_dir.relative_to(ROOT)
    present = {
        path.relative_to(skill_dir).as_posix()
        for path in (skill_dir / folder).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }
    named = set(re.findall(rf"(?<![\w/.-])({folder}/[\w./-]*\w)", text))
    problems = [f"{where}/SKILL.md names {name}, which does not exist" for name in sorted(named - present)]
    problems += [f"{where}/{name} is never named in SKILL.md" for name in sorted(present - named)]
    return problems


def skill_problems(skill_dir: Path, priced: bool) -> tuple[list[str], str | None, bool]:
    """A skill's problems, its metadata.version, and whether that line carries release-please's marker."""
    where = skill_dir.relative_to(ROOT)
    skill = skill_dir / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    block = frontmatter(text)
    if block is None:
        return [f"{where}/SKILL.md has no frontmatter"], None, False
    problems: list[str] = []

    lines = text.count("\n")
    if lines >= 500:
        problems.append(f"{where}/SKILL.md is {lines} lines; keep it under 500 and move detail into references/")

    problems += [f"{where}: {problem}" for problem in metadata_problems(block)]

    description = folded(block, "description")
    if not description:
        problems.append(f"{where}/SKILL.md's description is missing or is not a `>-` folded scalar")
    elif len(description) > 1024:
        problems.append(f"{where}'s description is {len(description)} characters; the limit is 1024")

    references = skill_dir / "references"
    named = set(re.findall(r"references/([a-z0-9-]+\.md)", text))
    present = {path.name for path in references.glob("*.md")}
    problems += [f"{where}/SKILL.md names references/{name}, which does not exist" for name in sorted(named - present)]
    problems += [f"{where}/references/{name} is never named in SKILL.md" for name in sorted(present - named)]

    for path in sorted(references.glob("*.md")):
        for name in re.findall(r"`([a-z0-9-]+\.md)`", path.read_text(encoding="utf-8")):
            if name != "SKILL.md" and name not in present:
                problems.append(f"{path.relative_to(ROOT)} names {name}, which does not exist")
        problems += contents_problems(path)

    for folder in ("scripts", "assets"):
        problems += bundled_problems(skill_dir, text, folder)

    if priced:
        evals = skill_dir.parent.parent / "evals"
        for path in [skill, *sorted(references.glob("*.md")), *sorted(evals.rglob("*.md"))]:
            problems += amount_problems(path)

    version = re.search(r'^[ \t]+version: "([^"]+)"[ \t]*(#.*)?$', block, re.M)
    if not version:
        problems.append(f'{where} has no `version: "X.Y.Z"` line under metadata')
        return problems, None, False
    return problems, version.group(1), RELEASE_MARKER in (version.group(2) or "")


def main() -> int:
    problems: list[str] = []
    found = plugins()
    if not found:
        problems.append("plugins/ holds no plugin with a .claude-plugin/plugin.json")
    names = [plugin.name for plugin in found]

    versions: dict[str, str | None] = {
        "version.txt": VERSION_FILE.read_text(encoding="utf-8").strip() if VERSION_FILE.exists() else None,
    }
    released: list[str] = []
    for plugin in found:
        where = plugin.relative_to(ROOT).as_posix()
        for manifest in (".claude-plugin/plugin.json", ".cursor-plugin/plugin.json"):
            path = plugin / manifest
            if not path.exists():
                problems.append(f"{where} has no {manifest}")
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            versions[f"{where}/{manifest}"] = data.get("version")
            released.append(f"{where}/{manifest}")
            if data.get("name") != plugin.name:
                problems.append(f"{where}/{manifest} is named {data.get('name')!r}, not its directory's {plugin.name!r}")
        found_skills = skills(plugin)
        if not found_skills:
            problems.append(f"{where} has no skills/<name>/SKILL.md")
        for skill_dir in found_skills:
            skill_where = skill_dir.relative_to(ROOT).as_posix()
            more, version, marked = skill_problems(skill_dir, plugin.name == PRICED_PLUGIN)
            problems += more
            versions[f"{skill_where}'s metadata.version"] = version
            released.append(f"{skill_where}/SKILL.md")
            if version and not marked:
                problems.append(
                    f"{skill_where}'s metadata.version line has no `# {RELEASE_MARKER}`, so release-please won't raise it"
                )

    if None in versions.values() or len(set(versions.values())) > 1:
        found_versions = ", ".join(f"{where} {value or '(missing)'}" for where, value in versions.items())
        problems.append(
            f"the versions differ ({found_versions}); release-please's release pull request raises them together"
        )

    config = json.loads(RELEASE_CONFIG.read_text(encoding="utf-8"))
    extra = {entry.get("path") for package in config["packages"].values() for entry in package.get("extra-files", [])}
    problems += [
        f".github/release-please/config.json's extra-files don't name {path}, so a release won't raise its version"
        for path in released
        if path not in extra
    ]

    marketplace = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
    listed = sorted((entry["name"], entry["source"]) for entry in marketplace["plugins"])
    if listed != sorted((name, f"./plugins/{name}") for name in names):
        problems.append(f"the marketplace does not list exactly the plugins in plugins/ ({', '.join(names)})")
    cursor = json.loads((ROOT / ".cursor-plugin/marketplace.json").read_text(encoding="utf-8"))
    listed = sorted((entry["name"], entry["source"]) for entry in cursor["plugins"])
    if listed != sorted((name, f"plugins/{name}") for name in names):
        problems.append(f"the Cursor marketplace does not list exactly the plugins in plugins/ ({', '.join(names)})")

    paths = json.loads((ROOT / "skills.sh.json").read_text(encoding="utf-8")).get("paths", [])
    if sorted(paths) != sorted(f"./plugins/{name}/skills" for name in names):
        problems.append("skills.sh.json does not list exactly each plugin's ./plugins/<name>/skills directory")

    for problem in problems:
        print(f"check_skill: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
