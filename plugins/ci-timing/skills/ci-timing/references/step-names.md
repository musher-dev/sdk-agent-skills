# Step names carry the phase

How a step's name tells the report which phase of a job it belongs to, how to name and rename steps in an adopter's
repository, and how to keep them named.

## Contents

- [Why the name](#why-the-name)
- [The dictionary](#the-dictionary)
- [Reading a name](#reading-a-name)
- [Naming and renaming steps](#naming-and-renaming-steps)
- [Adding a verb](#adding-a-verb)
- [The drift check](#the-drift-check)

## Why the name

The report reads a run through GitHub's REST API. For a job, "List jobs for a workflow run" returns the job's `name`,
`status`, `conclusion`, `created_at`, `started_at`, `completed_at`, runner fields and `steps`; each step has only
`status`, `conclusion`, `name`, `number`, `started_at` and `completed_at`
([workflow jobs](https://docs.github.com/en/rest/actions/workflow-jobs)). A job has no `needs` there, and a step has no
`id` and no `uses`. A YAML comment, an `env:` value or a custom key in the workflow file never reaches the API. So the
only place a phase can travel is the step's name, which GitHub defines as "a name for your step to display on GitHub"
([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)).

A step with no name is listed under a name GitHub makes from what it runs, such as `Run actions/checkout@<sha>`. The
report can't place it, and lists it as unclassified.

## The dictionary

`scripts/step-verbs.json` is the default dictionary, a plain JSON file:

- `phases`: eight phases, in the order a job runs them, each with a description: `setup`, `download`, `build`,
  `check`, `test`, `publish`, `report` and `teardown`.
- `verbs`: each verb mapped to exactly one phase. A verb is written as a sentence-case name starts with it, and may
  carry its particle (`Check out`, `Set up`, `Log in`) or a hyphen (`Type-check`).
- `rejected`: `Run`, `Do`, `Execute` and `Perform`. They say that a step does something, not what, so no phase can be
  read from them.

The canonical copy is the step verb dictionary in the public
[musher-dev/engineering-conventions](https://github.com/musher-dev/engineering-conventions) repository
(`definitions/github-actions/step-verbs.yml`), which the bundled JSON is converted from. A repository may keep its own
copy and add to it; it does not have to follow that repository.

Three placements need a choice, and the dictionary makes it:

- Restoring a cache is `download`; saving one is `teardown`.
- Uploading an artifact is `publish`, even when the next job is the reader.
- Commenting, opening an issue and recording a result are `report`.

## Reading a name

A name's phase is the phase of the **longest** verb it starts with. A verb matches when it is the whole name, or when
a space or a comma follows it. So `Check out the repository` is `setup`, although `Check` alone is `check`, and
`Check, lint and test the rules` is `check`.

The step-name check matches the verb exactly as the dictionary writes it, so `check out the repository` fails with
advice to write `Check out`. The report is more forgiving: it matches exactly too, and lists anything else as
unclassified, with its first word, on the page's Data quality section.

A name built from an expression (`name: ${{ matrix.task }}`) renders only in the run. The check skips it; the report
reads whatever it rendered to.

The first word decides the whole step's phase, so `Build and push the image` is `build`, although it also publishes.
When both halves take real time, splitting the step times each.

## Naming and renaming steps

Work through the inventory (SKILL.md, step 1) one workflow at a time:

1. Give every unnamed step a name. For the actions nearly every job uses:

   | Action | A name |
   | --- | --- |
   | `actions/checkout` | `Check out the repository` |
   | `actions/setup-node`, `actions/setup-python`, a tool installer | `Set up Node`, `Install the pinned tools` |
   | `actions/cache` | `Restore the dependency cache` |
   | `actions/download-artifact` | `Download the build output` |
   | `actions/upload-artifact` | `Upload the test results` |
   | `docker/login-action` | `Log in to the registry` |

2. Rename every step whose name starts with a rejected or unknown verb. Name what it does: `Test the API under
   coverage`, not `Run tests`; `Lint the workflows`, not `Run actionlint`.
3. Keep the rest of the name as it was when it already says what the step does. Other steps refer to a step through
   its `id` ([workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax)), so
   a rename changes what the log shows; search the repository for the old name anyway, in case a script or a doc
   quotes it.
4. Leave job names alone unless the repository asks: the report reads phases from steps only, and a job's name may be
   a check that branch protection requires.

## Adding a verb

When a repository's steps need a verb the dictionary lacks, propose it to the user before adding it, as a table of
verb, phase and the steps that need it. Add a verb only when:

- a real step needs it;
- it names one phase whatever follows it. `Ask`, `Tell`, `Plan` and `Copy` depend on the rest of the sentence, so they
  stay out, like the rejected verbs;
- it is written in sentence case, as names start with it.

Add it under `verbs` with its phase, in the repository's copy of `step-verbs.json`. Never map a verb to two phases,
and never add `runner` or `unclassified` as phases: the report keeps those two for GitHub's own steps and for names it
can't place.

## The drift check

`scripts/check_step_names.py` fails when any step in `.github/workflows/*.yml`, a composite action under
`.github/actions/` or a root `action.yml` has no name, or a name that doesn't start with a dictionary verb. It needs
PyYAML (`PyYAML>=6,<7`), which its header declares for `uv run --script`; install it however the repository installs
its other tools. It needs no Conftest and no network.

Wire it into the checks every pull request runs, as the `step-names` job in `assets/ci-timing-job.yml` does, and add
that job to the aggregate job's `needs`. Run it once locally first and fix every finding in the same pull request, so
the check is green from its first run. In Actions it prints each finding as an `::error` annotation on the step's
line.
