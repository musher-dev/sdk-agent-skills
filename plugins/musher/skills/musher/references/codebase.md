# A codebase: source you write, run with no build

Use this page when the user wants a small tool or page you write yourself, such as an internal dashboard, a form, an
admin page or a small API, and the session has Musher's MCP tools. A **codebase** is a hosted tree of files you write
path by path with tools: `edit_codebase` writes them, `read_codebases` reads them back, and `manage_codebases` removes
or restores them and runs them. `manage_codebases(action=deploy_codebase)` runs a codebase with no build and no image,
and answers its URL, behind sign-in.

**Codebases are not on for every organization.** Check that the tools are there before you plan around them
([When the tools are missing](#when-the-tools-are-missing)), and tell the person plainly when they aren't.

**Never put application source in a component's `spec.workload.files`, or in a `command:` heredoc.** Those are for
configuration. Source goes in a codebase, and a codebase is what runs it.

## Contents

- [When a codebase fits](#when-a-codebase-fits)
- [When the tools are missing](#when-the-tools-are-missing)
- [Write the files, with no shell](#write-the-files-with-no-shell)
- [Upload a local folder](#upload-a-local-folder)
- [Deploy it](#deploy-it)
- [Change it, and undo a change](#change-it-and-undo-a-change)
- [What isn't available yet](#what-isnt-available-yet)

## When a codebase fits

A codebase runs on one of three runtimes, chosen from the file at its root:

| Runtime | Root file | What runs |
| --- | --- | --- |
| `STATIC` | `index.html` | The files are served as they are |
| `NODE` | `package.json` | `npm start` (its `start` script, else `server.js`) |
| `PYTHON` | `main.py` | `python3 main.py` |

- **Nothing is installed when it starts.** Use the standard library (Python's `http.server` and `sqlite3`, Node's
  `http`), or vendor the dependencies into the codebase. A program that needs `pip install` or `npm install` at start,
  a compiler, or system packages needs an image instead (`deploy-own-app.md`).
- **A front end with a build step:** build it locally and write the built output (`dist/` or `build/`), with its
  `index.html` at the codebase's root.
- It listens on `0.0.0.0:8080`. The files are mounted read-only at `/srv/app`.
- **Data that must last** goes on a data volume (`body.dataVolume` of `manage_codebases(action=deploy_codebase)`,
  mounted at `/data` unless you name another path), such as a SQLite file. Nothing can be written next to the source.
- **Secrets go in organization variables, never in a file.** The API refuses a `.env` file (a `.env.example`,
  `.env.sample` or `.env.template` is accepted). Create the variable with `change_settings(action=create_variable)`
  (`isSensitive` for a secret) and map it in the deploy's `body.variables`.

## When the tools are missing

Musher turns these features on separately, and until one is on for the organization, the server leaves it out of
the tool list rather than refusing it. Read what is listed:

| What the tool list shows | What it means |
| --- | --- |
| No `read_codebases`, `edit_codebase` or `manage_codebases` at all | The organization doesn't have codebases yet |
| `read_codebases` only | The role chosen for this connection only reads codebases |
| `manage_codebases`, but not `manage_codebases(action=deploy_codebase)` among its actions | Codebases can be written, but running one isn't available yet, or the role can't create deployments |

- A client with tool search loads only a few tools up front: search for "codebase" by what it does before you
  decide a tool is missing.
- A call to an action a tool doesn't list is refused as one the tool doesn't have. Don't retry it.
- Over the API, the same features answer instead of hiding: the codebase routes `404`.

When one is missing, say so to the person first, in plain words, before you offer anything else. For example:
"Musher hasn't turned on codebases for your organization yet, so I can't host this as a codebase." Don't guess when
it will be on, and don't call it an error on their side. Then offer what does work: the same source in a container
image they build and push (`deploy-own-app.md`). Never fall back to putting the source in a component's `files` or a
`command:`, and never imitate a missing feature with other tools.

## Write the files, with no shell

1. `edit_codebase(action=create_codebase)` with `body.name` (lowercase letters, digits and hyphens, starting with a
   letter; unique among the organization's codebases) and, optionally, up to 100 first files in `body.files`. Keep
   its `id`.
2. `edit_codebase(action=write_codebase_files)` with `codebase_id` and `body.files`: up to 100 files in one change,
   or none of them. Each file has a `path` (relative, no leading `/`) and exactly one of `content` (UTF-8 text),
   `contentBase64` (a small binary file) or `blobDigest` (an uploaded file).
3. For a small change to one text file, `edit_codebase(action=edit_codebase_file)` replaces exact text
   (`body.edits[].oldText` and `newText`). Read the file first with `read_codebases(action=read_codebase_file)`.
4. `read_codebases(action=list_codebase_files)`, `read_codebases(action=search_codebase_files)`,
   `edit_codebase(action=move_codebase_file)` and `manage_codebases(action=remove_codebase_files)` do what they say.

To write only over what you read, pass the `generation` you last read (`read_codebases(action=get_codebase)`) as
`body.expectedGeneration`, or a file's digest from a read as its `expectedDigest` (`null`: the file must not exist
yet). A mismatch refuses the whole change.

## Upload a local folder

With a shell and the source on disk, don't read the files into the conversation. Send them straight to storage:

1. `edit_codebase(action=create_codebase)` with `body.name` and no files.
2. Hash the folder. The skill's script skips `.git`, `node_modules`, `.venv`, `__pycache__` and every `.env*` file
   (`--keep node_modules` keeps dependencies vendored there; pass the same flags to `put`):

   ```bash
   python3 <skill directory>/scripts/codebase_upload.py manifest ./dist > manifest.json
   ```

3. For each batch in `contentBatches` (at most 200), call `edit_codebase(action=open_codebase_upload)` with
   `codebase_id` and `body.contents` set to the batch. Save each answer, as the tool returned it, to a file
   (`uploads-1.json`, …). Each `upload` URL is a credential that expires: don't show it to the user.
4. PUT the files the platform doesn't hold yet (it skips each `alreadyStored` one):

   ```bash
   python3 <skill directory>/scripts/codebase_upload.py put ./dist uploads-1.json
   ```

5. For each batch in `fileBatches` (at most 100), call `edit_codebase(action=write_codebase_files)` with
   `body.files` set to the batch. Each file names its `blobDigest`. An upload never written is deleted after a day.

Without the script, do the same by hand: `sha256sum` and size per file, `edit_codebase(action=open_codebase_upload)`,
then `curl -T <file>` with exactly the headers each `upload` names.

## Deploy it

1. **Price it.** A new deployment runs on `general.standard.small` unless you pass `body.computeProfile`.
   `read_infrastructure(action=get_compute_profile_pricing)` with that `slug` gives the hourly rate. Tell the user the
   figure, the profile, and that a data volume's storage is billed apart. Wait for a yes (rule 2 in SKILL.md).
2. `manage_codebases(action=deploy_codebase)` with `body.codebaseId`, and as needed `body.runtime` (omit it to infer
   it), `body.dataVolume` (`sizeGib`), `body.variables` (`{"OPENAI_API_KEY": "openai.apiKey"}`: the environment
   variable, then the path of the organization variable) and `body.name`. Send an `idempotencyKey`. Leave
   `body.access` at `RESTRICTED` unless the user asks for a public, unauthenticated address.
3. The answer holds `deployment`, `url`, `outcome` (`CREATED`, `UPDATED` or `UNCHANGED`), `runtime` and
   `snapshotDigest`. A refusal changes nothing: see `troubleshoot.md`, "A codebase deploy refused".
4. Poll `read_deployments(action=get_deployment)` with `deployment.metadata.id` until `status.phase` is `ACTIVE` and
   `status.readiness` is `READY`. Then give the user the URL. If `url` was `null`, read it from
   `read_deployments(action=list_deployment_endpoints)`.

The URL is behind Musher's sign-in: a browser is sent to sign in, and a script gets `401`. Report the deployment's
readiness, and say a person has to open the URL to see it. It admits members the endpoint's policy allows
(`manage_deployment(action=set_endpoint_access_policy)`; deployment managers by default).

## Change it, and undo a change

- Write the change, then call `manage_codebases(action=deploy_codebase)` again with the same `codebaseId`. It
  snapshots the files and rolls the same deployment onto them, keeping its URL. An unchanged codebase answers
  `UNCHANGED`. When several deployments run one codebase, name the one to move with `body.deploymentId`.
- `edit_codebase(action=create_codebase_snapshot)` seals the current files without deploying.
  `read_codebases(action=list_codebase_snapshots)` and `read_codebases(action=list_codebase_snapshot_changes)`
  (`since: "HEAD"` for what changed since a snapshot) show the history.
- **If a change breaks the tool,** do both: roll the deployment back
  (`read_deployments(action=list_deployment_releases)`, then `manage_deployment(action=rollback_deployment)` with an
  `isRollbackEligible` release's `recordId`), and put the files back with `manage_codebases(action=restore_codebase)`
  (`body.snapshotDigest`: the `snapshotDigest` the last good deploy answered, or the right one from
  `read_codebases(action=list_codebase_snapshots)`). Without the restore, the next deploy runs the broken files
  again. Confirm both with the user first.

## What isn't available yet

Musher doesn't yet let people outside the organization view a deployment, and doesn't stop an idle deployment on its
own.

- **Sharing outside the organization:** if the user asks, tell them it isn't available yet. Don't open the endpoint
  to everyone (`access: OPEN`) instead, unless they ask for exactly that knowing anyone with the URL gets in.
- **Cost while nobody uses it:** a deployed codebase runs, and bills compute, until someone suspends it. Say so, and
  don't promise the user it stops on its own. Suspending it is `manage_deployment(action=suspend_deployment)`; confirm
  first.
