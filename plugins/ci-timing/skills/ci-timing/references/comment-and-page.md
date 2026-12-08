# The comment and the page

What a pull request's CI timing comment and page show, and what each number means. `scripts/ci_timing.py` writes
both; this is what to tell a user who asks what a number is.

## Contents

- [The comment](#the-comment)
- [The page](#the-page)
- [The measures](#the-measures)
- [The record](#the-record)

## The comment

One comment on the pull request, opening with `<!-- ci-timing-report -->` and updated on every push:

- **Wall**: the headline run's start to its end, "so far" while another workflow of the commit still runs.
- **Job time**: every job's run time across the commit's runs, added up: the machine time the commit used. Jobs run
  at once, so it exceeds the wall.
- **Queue**: from the run's start to its first job starting, and the sum of every job's wait for a machine.
- **Whole pull request**: job time across every run of the pull request's branch, earlier pushes and re-runs
  included, and how many runs that was.
- **Time by phase**: step time per phase, largest first, with its share.
- **Critical path**: the chain of jobs that set the headline run's end, each with its run time.
- A link to the page, and a line when the page's Data quality section has notes.

## The page

`ci-timing.html`: one static file, inline CSS and SVG, readable with no script and in light or dark mode.

| Section | Shows |
| --- | --- |
| Headline | The comment's numbers as tiles, plus the job time of earlier attempts when the run was re-run |
| Critical path | Each job on it: how long it waited for the job before, queued for a machine, and ran |
| Job waterfall | For every run of the commit (the headline run open), each job as a bar on the run's timeline, split by step phase, with its queue as a line; ◆ marks the critical path, failures are named |
| Time by phase | Step time per phase, as bars, with shares and step counts |
| Slowest steps | The 15 longest steps, with phase and job |
| Data quality | API calls that failed, runs still in progress, jobs carried from an earlier attempt, overlapping steps, and every unclassified step name with its time |

Every job links to its log on GitHub.

## The measures

- **Phase**: the phase of the longest dictionary verb a step's name starts with (`step-names.md`). GitHub's own steps
  (`Set up job`, `Complete job`, `Post …`) are `runner`; a step the dictionary can't place is `unclassified`.
  Phase colours follow the dictionary's order, so a phase keeps its colour from one report to the next.
- **Counted step time**: a step's seconds that no earlier step of its job covered (`traps.md`, whole-second
  timestamps).
- **Queue (a job)**: its `created_at` to its `started_at`: from its needs being met to a runner taking it.
- **Gate**: a job of a minute or less that started once at least two jobs before it had finished, such as an aggregate
  "required" job. A gate is never a culprit.
- **Culprit**: a job that failed, including one `cancelled` with a failed step (`traps.md`).
- **Carried job**: a job a re-run kept from an earlier attempt; it isn't drawn and adds nothing to this attempt.
- **Planned skip**: a job its `if:` skipped, with no runner and no steps.
- **Superseded**: an earlier run of the branch that was cancelled while a newer run of the same workflow exists.

## The record

`ci-timing.json` holds everything the page shows, for loading elsewhere. Its run, job and commit fields use
OpenTelemetry's semantic-convention attribute names, so a team's other CI data can join it:

| Field | OpenTelemetry attribute |
| --- | --- |
| Workflow name, run id, run URL, run result | `cicd.pipeline.name`, `cicd.pipeline.run.id`, `cicd.pipeline.run.url.full`, `cicd.pipeline.result` |
| Job name, job id, job URL, job result | `cicd.pipeline.task.name`, `cicd.pipeline.task.run.id`, `cicd.pipeline.task.run.url.full`, `cicd.pipeline.task.run.result` |
| Runner | `cicd.worker.name` |
| Head commit, branch, pull request | `vcs.ref.head.revision`, `vcs.ref.head.name`, `vcs.change.id` |

The CI/CD attributes and their result values (`success`, `failure`, `cancellation`, `error`, `skip`, `timeout`) are
in OpenTelemetry's [CI/CD registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/cicd/), and the
VCS ones in its [VCS registry](https://opentelemetry.io/docs/specs/semconv/registry/attributes/vcs/); all were
release candidates when this was written. Phases, outcomes and the measures above are the report's own fields.
Durations are whole seconds and times are UTC.
