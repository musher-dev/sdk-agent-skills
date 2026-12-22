-- The CI collector's tables and views, in PostgreSQL 14 or later.
--
-- Part of the ci-dashboard Agent Skill (https://github.com/musher-dev/sdk-agent-skills, MIT).
-- ci_collector.py applies this file when it starts, in one transaction, and again whenever the file changes: tables
-- are only ever created, and the views and functions are dropped and made again. A new column on a table that already
-- exists needs an ALTER TABLE ... ADD COLUMN IF NOT EXISTS of its own, below the table.
--
-- The tables hold what GitHub's REST API answers, with the few columns ci_collector.py derives from one run alone. The
-- views carry every definition that needs more than one run (the pull request a run belongs to, the kind of change, a
-- run a newer push replaced, a job that passed when re-run), so none is ever out of date.
-- A repository is OWNER/NAME. Every time is UTC.

DROP FUNCTION IF EXISTS ci_pull_request_costs(text, text[], timestamptz, timestamptz);
DROP FUNCTION IF EXISTS ci_pushes(text, text[], timestamptz, timestamptz);
DROP FUNCTION IF EXISTS ci_periods(timestamptz, timestamptz);
DROP VIEW IF EXISTS ci_data_quality;
DROP VIEW IF EXISTS ci_job_facts;
DROP VIEW IF EXISTS ci_run_facts;

-- The collector's own notes, per repository: how far it has read, when it last succeeded, why it last failed.
CREATE TABLE IF NOT EXISTS ci_state (
  repository text NOT NULL,
  key text NOT NULL,
  value text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (repository, key)
);

CREATE TABLE IF NOT EXISTS ci_workflows (
  repository text NOT NULL,
  workflow_id bigint NOT NULL,
  name text NOT NULL,
  path text NOT NULL,
  state text NOT NULL,
  PRIMARY KEY (repository, workflow_id)
);

-- Each run as GitHub last listed it, with its latest attempt. outcome is final once jobs_as_of equals updated_at: its
-- jobs were read after GitHub last changed the run. jobs_failure is why they could not be read, until they are.
CREATE TABLE IF NOT EXISTS ci_runs (
  run_id bigint PRIMARY KEY,
  repository text NOT NULL,
  workflow_id bigint NOT NULL,
  workflow_name text NOT NULL,
  run_number integer NOT NULL,
  run_attempt integer NOT NULL,
  event text NOT NULL,
  head_repository text,
  head_branch text,
  head_sha text NOT NULL,
  title text NOT NULL,
  commit_title text,
  pr_number integer,
  stage text NOT NULL,
  actor_login text,
  status text NOT NULL,
  conclusion text,
  outcome text,
  github_status_stale boolean NOT NULL,
  created_at timestamptz NOT NULL,
  run_started_at timestamptz,
  updated_at timestamptz NOT NULL,
  html_url text NOT NULL,
  jobs_as_of timestamptz,
  jobs_failure text
);

CREATE INDEX IF NOT EXISTS ci_runs_created ON ci_runs (repository, created_at);
CREATE INDEX IF NOT EXISTS ci_runs_numbers ON ci_runs (workflow_id, run_number);
CREATE INDEX IF NOT EXISTS ci_runs_replacing ON ci_runs (workflow_id, event, created_at);

-- echo_failure: the attempt's only failed jobs are gates, and another job was cancelled.
CREATE TABLE IF NOT EXISTS ci_run_attempts (
  run_id bigint NOT NULL REFERENCES ci_runs ON DELETE CASCADE,
  run_attempt integer NOT NULL,
  started_at timestamptz,
  completed_at timestamptz,
  outcome text,
  echo_failure boolean NOT NULL,
  wall_seconds bigint,
  queue_seconds bigint,
  machine_seconds bigint NOT NULL,
  jobs integer NOT NULL,
  executed_jobs integer NOT NULL,
  finisher_job_id bigint,
  PRIMARY KEY (run_id, run_attempt)
);

CREATE TABLE IF NOT EXISTS ci_jobs (
  job_id bigint PRIMARY KEY,
  run_id bigint NOT NULL REFERENCES ci_runs ON DELETE CASCADE,
  run_attempt integer NOT NULL,
  name text NOT NULL,
  family text NOT NULL,
  shard integer,
  shards integer,
  status text NOT NULL,
  conclusion text,
  outcome text,
  executed boolean NOT NULL,
  carried boolean NOT NULL,
  is_gate boolean NOT NULL,
  created_at timestamptz,
  started_at timestamptz,
  completed_at timestamptz,
  duration_seconds bigint,
  runner_seconds bigint,
  queue_seconds bigint,
  start_offset_seconds bigint,
  end_offset_seconds bigint,
  runner_name text,
  labels text[] NOT NULL,
  failed_step text,
  html_url text NOT NULL
);

CREATE INDEX IF NOT EXISTS ci_jobs_run ON ci_jobs (run_id, run_attempt);

-- The steps of each job that ran, deleted after CI_KEEP_STEPS_DAYS.
CREATE TABLE IF NOT EXISTS ci_steps (
  job_id bigint NOT NULL REFERENCES ci_jobs ON DELETE CASCADE,
  number integer NOT NULL,
  name text NOT NULL,
  status text NOT NULL,
  conclusion text,
  started_at timestamptz,
  completed_at timestamptz,
  duration_seconds bigint,
  PRIMARY KEY (job_id, number)
);

CREATE TABLE IF NOT EXISTS ci_pull_requests (
  repository text NOT NULL,
  number integer NOT NULL,
  title text NOT NULL,
  author_login text,
  is_bot boolean NOT NULL,
  draft boolean NOT NULL,
  head_repository text,
  head_ref text NOT NULL,
  base_ref text NOT NULL,
  is_release boolean NOT NULL,
  created_at timestamptz NOT NULL,
  updated_at timestamptz NOT NULL,
  closed_at timestamptz,
  merged_at timestamptz,
  merge_commit_sha text,
  html_url text NOT NULL,
  PRIMARY KEY (repository, number)
);

CREATE INDEX IF NOT EXISTS ci_pull_requests_branch ON ci_pull_requests (repository, head_ref, created_at);
CREATE INDEX IF NOT EXISTS ci_pull_requests_merged ON ci_pull_requests (repository, merged_at);
CREATE INDEX IF NOT EXISTS ci_pull_requests_commit ON ci_pull_requests (repository, merge_commit_sha);

-- GitHub's own count of the runs created on each UTC day, read once a day: ci_data_quality compares the copy with it.
CREATE TABLE IF NOT EXISTS ci_github_run_counts (
  repository text NOT NULL,
  day date NOT NULL,
  runs integer NOT NULL,
  checked_at timestamptz NOT NULL,
  PRIMARY KEY (repository, day)
);

-- Each run with what its other rows say of it:
--   workflow       the workflow's name; a run's own name can change from run to run
--   pr_number      the run's own; else, for a pull request's run, the pull request whose branch is the run's and that
--                  was open when the run was created (GitHub names no pull request on a run from a fork, or once the
--                  pull request closes); else, for a push, the pull request that commit merged
--   change_type    the Conventional Commits type of the pull request's title, else of the commit's or the run's own;
--                  'release' for a release; '(none)' when the title has none of the types listed below, which is
--                  where to add one of your own; null for a background run
--   outcome        ci_runs.outcome, or 'superseded' for a cancelled run that a newer one replaced: same workflow,
--                  branch and event, created before this one ended
--   wall, queue    its latest attempt's; machine_seconds is every attempt's
CREATE VIEW ci_run_facts AS
SELECT
  r.run_id,
  r.repository,
  r.workflow_id,
  COALESCE(w.name, r.workflow_name) AS workflow,
  w.path AS workflow_path,
  r.run_number,
  r.run_attempt,
  r.event,
  r.stage,
  r.head_branch,
  r.head_sha,
  r.title,
  COALESCE(r.pr_number, found.number) AS pr_number,
  CASE
    WHEN r.stage = 'background' THEN NULL
    WHEN r.stage IN ('release', 'release_pr') OR COALESCE(named.is_release, found.is_release, false) THEN 'release'
    ELSE COALESCE(lower((regexp_match(COALESCE(named.title, found.title, r.commit_title, r.title),
      '^(build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)(\([^)]*\))?!?: ', 'i'))[1]), '(none)')
  END AS change_type,
  CASE
    WHEN (r.outcome = 'cancelled' OR (r.outcome = 'failed' AND attempts.echo_failure)) AND EXISTS (
      SELECT 1
      FROM ci_runs AS newer
      WHERE newer.workflow_id = r.workflow_id
        AND newer.event = r.event
        AND newer.head_branch IS NOT DISTINCT FROM r.head_branch
        AND newer.head_repository IS NOT DISTINCT FROM r.head_repository
        AND newer.created_at > r.created_at
        AND newer.created_at <= r.updated_at
    ) THEN 'superseded'
    ELSE r.outcome
  END AS outcome,
  r.status,
  r.conclusion,
  r.github_status_stale,
  r.created_at,
  attempts.started_at,
  attempts.completed_at,
  attempts.wall_seconds,
  attempts.queue_seconds,
  attempts.machine_seconds,
  attempts.first_attempt_outcome,
  r.actor_login,
  r.html_url,
  r.jobs_as_of IS NOT NULL AS jobs_loaded
FROM ci_runs AS r
LEFT JOIN ci_workflows AS w ON w.repository = r.repository AND w.workflow_id = r.workflow_id
CROSS JOIN LATERAL (
  SELECT
    max(a.started_at) FILTER (WHERE a.run_attempt = r.run_attempt) AS started_at,
    max(a.completed_at) FILTER (WHERE a.run_attempt = r.run_attempt) AS completed_at,
    max(a.wall_seconds) FILTER (WHERE a.run_attempt = r.run_attempt) AS wall_seconds,
    max(a.queue_seconds) FILTER (WHERE a.run_attempt = r.run_attempt) AS queue_seconds,
    COALESCE(bool_or(a.echo_failure) FILTER (WHERE a.run_attempt = r.run_attempt), false) AS echo_failure,
    sum(a.machine_seconds) AS machine_seconds,
    max(CASE WHEN a.echo_failure THEN 'cancelled' ELSE a.outcome END) FILTER (WHERE a.run_attempt = 1)
      AS first_attempt_outcome
  FROM ci_run_attempts AS a
  WHERE a.run_id = r.run_id
) AS attempts
LEFT JOIN LATERAL (
  SELECT p.title, p.is_release
  FROM ci_pull_requests AS p
  WHERE p.repository = r.repository AND p.number = r.pr_number
) AS named ON true
LEFT JOIN LATERAL (
  (SELECT p.number, p.title, p.is_release
   FROM ci_pull_requests AS p
   WHERE r.pr_number IS NULL
     AND r.event IN ('pull_request', 'pull_request_target')
     AND p.repository = r.repository
     AND p.head_ref = r.head_branch
     AND p.head_repository IS NOT DISTINCT FROM r.head_repository
     AND p.created_at <= r.created_at
     AND (p.closed_at IS NULL OR p.closed_at >= r.created_at)
   ORDER BY p.created_at DESC
   LIMIT 1)
  UNION ALL
  (SELECT p.number, p.title, p.is_release
   FROM ci_pull_requests AS p
   WHERE r.pr_number IS NULL
     AND r.stage IN ('main', 'release')
     AND p.repository = r.repository
     AND p.merge_commit_sha = r.head_sha
     AND p.merged_at IS NOT NULL
   LIMIT 1)
  LIMIT 1
) AS found ON true;

-- Each job with its run's facts:
--   result           its outcome, except that a gate which failed only because another job of its attempt failed or was
--                    cancelled is 'cancelled': it repeats their result and says nothing of its own
--   is_finisher      its attempt waited for it last, gates aside
--   passed_on_retry  it failed, and the same job passed in a later attempt of the run: a flaky job
CREATE VIEW ci_job_facts AS
SELECT
  j.job_id,
  j.run_id,
  j.run_attempt,
  j.name,
  j.family,
  j.shard,
  j.shards,
  j.status,
  j.outcome,
  CASE
    WHEN j.is_gate AND j.outcome = 'failed' AND EXISTS (
      SELECT 1
      FROM ci_jobs AS other
      WHERE other.run_id = j.run_id
        AND other.run_attempt = j.run_attempt
        AND other.job_id <> j.job_id
        AND other.outcome IN ('failed', 'cancelled')
    ) THEN 'cancelled'
    ELSE j.outcome
  END AS result,
  j.executed AND NOT j.carried AS ran,
  j.is_gate,
  COALESCE(j.job_id = a.finisher_job_id, false) AS is_finisher,
  j.outcome = 'failed' AND NOT j.carried AND EXISTS (
    SELECT 1
    FROM ci_jobs AS later
    WHERE later.run_id = j.run_id
      AND later.run_attempt > j.run_attempt
      AND later.name = j.name
      AND later.executed
      AND NOT later.carried
      AND later.outcome = 'passed'
  ) AS passed_on_retry,
  j.created_at,
  j.started_at,
  j.completed_at,
  j.duration_seconds,
  j.runner_seconds,
  j.queue_seconds,
  j.start_offset_seconds,
  j.end_offset_seconds,
  j.runner_name,
  j.labels,
  j.failed_step,
  j.html_url,
  f.repository,
  f.workflow,
  f.stage,
  f.pr_number,
  f.head_branch,
  f.change_type,
  f.outcome AS run_outcome,
  j.run_attempt = f.run_attempt AS latest_attempt,
  f.created_at AS run_created_at
FROM ci_jobs AS j
JOIN ci_run_facts AS f ON f.run_id = j.run_id
LEFT JOIN ci_run_attempts AS a ON a.run_id = j.run_id AND a.run_attempt = j.run_attempt;

-- The two periods a tile compares: the range's last 3 days, and what comes before them. A range under 6 days is split in
-- half.
CREATE FUNCTION ci_periods(in_from timestamptz, in_to timestamptz)
RETURNS TABLE (lo timestamptz, hi timestamptz)
LANGUAGE sql STABLE
AS $$
  WITH bounds AS (
    SELECT in_from AS first, least(in_to, now()) AS last
  ), cut AS (
    SELECT first, last, greatest(last - interval '3 days', first + (last - first) / 2) AS middle FROM bounds
  )
  SELECT first, middle FROM cut
  UNION ALL
  SELECT middle, last FROM cut
$$;

-- One row for each push to a pull request (each head commit), over the chosen workflows:
--   wall_seconds     the slowest of them: they start together, so this is what the pull request waited
--   machine_seconds  all of them added up, every attempt
--   outcome          failed if one failed, cancelled if one was cancelled or replaced, passed if they passed, null
--                    while one runs
--   first_outcome    the same of each run's first attempt
-- Release pull requests are left out.
CREATE FUNCTION ci_pushes(in_repository text, in_workflows text[], in_from timestamptz, in_to timestamptz)
RETURNS TABLE (
  pr_number integer, head_sha text, change_type text, created_at timestamptz, completed_at timestamptz,
  wall_seconds bigint, machine_seconds numeric, outcome text, first_outcome text, reruns bigint
)
LANGUAGE sql STABLE
AS $$
  SELECT
    r.pr_number,
    r.head_sha,
    min(r.change_type),
    min(r.created_at),
    max(r.completed_at),
    max(r.wall_seconds),
    sum(r.machine_seconds),
    CASE
      WHEN bool_or(r.outcome = 'failed') THEN 'failed'
      WHEN bool_or(r.outcome IN ('cancelled', 'superseded')) THEN 'cancelled'
      WHEN bool_or(r.outcome IS NULL OR r.outcome = 'stuck') THEN NULL
      WHEN bool_or(r.outcome = 'passed') THEN 'passed'
      ELSE 'skipped'
    END,
    CASE
      WHEN bool_or(r.first_attempt_outcome = 'failed') THEN 'failed'
      WHEN bool_or(r.first_attempt_outcome = 'cancelled') THEN 'cancelled'
      WHEN bool_or(r.first_attempt_outcome = 'passed') THEN 'passed'
    END,
    count(*) FILTER (WHERE r.run_attempt > 1)
  FROM ci_run_facts AS r
  WHERE r.repository = in_repository
    AND r.stage = 'pr'
    AND r.workflow = ANY (in_workflows)
    AND r.created_at >= in_from
    AND r.created_at <= in_to
  GROUP BY r.pr_number, r.head_sha
$$;

-- One row for each pull request merged in the range, releases left out:
--   ci_seconds       its pushes' waits added up, over the chosen workflows
--   machine_seconds  every workflow's machine time, chosen or not
CREATE FUNCTION ci_pull_request_costs(in_repository text, in_workflows text[], in_from timestamptz, in_to timestamptz)
RETURNS TABLE (
  number integer, change_type text, created_at timestamptz, merged_at timestamptz, pushes bigint,
  failed_pushes bigint, reruns numeric, ci_seconds numeric, machine_seconds numeric, first_green_seconds bigint
)
LANGUAGE sql STABLE
AS $$
  WITH merged AS MATERIALIZED (
    SELECT p.number, p.title, p.created_at, p.merged_at
    FROM ci_pull_requests AS p
    WHERE p.repository = in_repository
      AND p.merged_at >= in_from
      AND p.merged_at <= in_to
      AND NOT p.is_release
  ),
  -- The runs of those pull requests were created after the oldest of them was opened.
  pushes AS MATERIALIZED (
    SELECT * FROM ci_pushes(in_repository, in_workflows, (SELECT min(m.created_at) FROM merged AS m), in_to)
  ),
  machine AS MATERIALIZED (
    SELECT r.pr_number, sum(r.machine_seconds) AS machine_seconds
    FROM ci_run_facts AS r
    WHERE r.repository = in_repository
      AND r.stage = 'pr'
      AND r.created_at >= (SELECT min(m.created_at) FROM merged AS m)
      AND r.created_at <= in_to
    GROUP BY r.pr_number
  )
  SELECT
    m.number,
    COALESCE(lower(substring(m.title FROM '^([A-Za-z]+)(?:\([^)]*\))?!?: ')), '(none)'),
    m.created_at,
    m.merged_at,
    count(u.head_sha),
    count(*) FILTER (WHERE u.outcome = 'failed'),
    COALESCE(sum(u.reruns), 0),
    sum(u.wall_seconds),
    min(x.machine_seconds),
    extract(epoch FROM min(u.completed_at) FILTER (WHERE u.outcome = 'passed') - m.created_at)::bigint
  FROM merged AS m
  LEFT JOIN pushes AS u ON u.pr_number = m.number
  LEFT JOIN machine AS x ON x.pr_number = m.number
  GROUP BY m.number, m.title, m.created_at, m.merged_at
$$;

-- Whether the copy can be trusted: one row for each problem, none when there is none.
--   run_count_differs    GitHub counts a different number of runs for a day
--   missing_run_numbers  a workflow's run numbers between its first and last that are not here (GitHub numbers a
--                        workflow's runs 1, 2, 3, ...; a deleted run leaves a gap too)
--   runs_without_jobs    a run that finished over 30 minutes ago whose jobs could not be read, with why
--   runs_to_read         runs that finished over 30 minutes ago whose turn has not come: the first copy is under way,
--                        or CI makes more runs than CI_MAX_CALLS lets a pass read
--   stuck_runs           a run not finished a day after it was created
--   stale_github_status  a run GitHub calls unfinished though every job of it has finished
--   collector_failure    the collector's last pass failed, with why
CREATE VIEW ci_data_quality AS
SELECT 'run_count_differs' AS check_name, c.repository, c.day::text AS subject,
  abs(c.runs - COALESCE(here.runs, 0))::bigint AS problems,
  format('GitHub counted %s runs, the copy holds %s (checked %s)', c.runs, COALESCE(here.runs, 0),
    to_char(c.checked_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI "UTC"')) AS detail
FROM ci_github_run_counts AS c
LEFT JOIN (
  SELECT r.repository, (r.created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS runs
  FROM ci_runs AS r
  GROUP BY 1, 2
) AS here ON here.repository = c.repository AND here.day = c.day
WHERE c.runs <> COALESCE(here.runs, 0)
UNION ALL
SELECT 'missing_run_numbers', gap.repository, COALESCE(w.name, gap.workflow_name), sum(gap.missing)::bigint,
  format('first missing: run %s', min(gap.first_missing))
FROM (
  SELECT r.repository, r.workflow_id, r.workflow_name,
    lead(r.run_number) OVER numbered - r.run_number - 1 AS missing,
    r.run_number + 1 AS first_missing
  FROM ci_runs AS r
  WINDOW numbered AS (PARTITION BY r.repository, r.workflow_id ORDER BY r.run_number)
) AS gap
LEFT JOIN ci_workflows AS w ON w.repository = gap.repository AND w.workflow_id = gap.workflow_id
WHERE gap.missing > 0
GROUP BY gap.repository, gap.workflow_id, COALESCE(w.name, gap.workflow_name)
UNION ALL
SELECT 'runs_without_jobs', r.repository, r.run_id::text, 1, r.jobs_failure
FROM ci_runs AS r
WHERE r.status = 'completed'
  AND r.updated_at < now() - interval '30 minutes'
  AND r.jobs_failure IS NOT NULL
UNION ALL
SELECT 'runs_to_read', r.repository, 'from ' || to_char(min(r.created_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD'), count(*),
  'their jobs are still to be read, newest first'
FROM ci_runs AS r
WHERE r.status = 'completed'
  AND r.updated_at < now() - interval '30 minutes'
  AND r.jobs_as_of IS DISTINCT FROM r.updated_at
  AND r.jobs_failure IS NULL
GROUP BY r.repository
UNION ALL
SELECT 'stuck_runs', r.repository, r.run_id::text, 1, format('%s, created %s', r.status, r.created_at)
FROM ci_runs AS r
WHERE r.outcome = 'stuck'
UNION ALL
SELECT 'stale_github_status', r.repository, r.run_id::text, 1,
  format('GitHub says %s; its jobs say %s', r.status, r.outcome)
FROM ci_runs AS r
WHERE r.github_status_stale
UNION ALL
SELECT 'collector_failure', failed.repository, 'the last pass', 1, failed.value
FROM ci_state AS failed
LEFT JOIN ci_state AS succeeded ON succeeded.repository = failed.repository AND succeeded.key = 'last_success_at'
WHERE failed.key = 'last_failure'
  AND (succeeded.updated_at IS NULL OR failed.updated_at > succeeded.updated_at);
