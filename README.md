# claude-dbx-gitlab-flow

`gitlab-flow` is a Claude Code plugin for GitLab repos where Claude Code and Databricks Genie Code work together. Claude creates the branch, runs the checks, opens the merge request, watches it, starts the allowed deploy jobs after the merge, then cleans up. You only click Merge.

The plugin holds what is the same in every repo. Each repo keeps its own rules in `.claude/gitlab-flow.json`.

## Prerequisites

In GitLab:

- Databricks bundles are deployed by manual jobs. Their CLI prints the line `Resources: <n> created, <n> changed, <n> deleted` (read in the source of version 1.21.0), and names each deleted resource. That is the default: the direct engine, without `-q`.
- The merge method is "Merge commit". The semi-linear and fast-forward methods are not handled.
- "Pipelines must succeed" is on. If it is off, GitLab calls a request mergeable before its checks have run, and the page opens too early.

In Databricks:

- Each user has one Git folder of the repo, under `/Users`.
- That folder does not use the Git CLI. Databricks leaves such folders out of its list, so `branch --folder` would not find it, and `clean` would not see that a branch is in use there.
- `branch --folder` has not been tried with notebooks in the repo. If Databricks exports them under another name, the outcome is BUSY and nothing moves.

On the laptop:

- macOS, or Linux (WSL included, not tested yet). Windows without WSL is not supported.
- Python 3.9 or later.
- `git`, `glab` and `databricks`, signed in.

On macOS with Chrome, the merge request page opens by itself when you can merge. Elsewhere, you get the link.

## Installation and first use

### Set up the project, once

Do all of this on one branch, so that the new rules and the plugin reach your target branch together.

1. Correct what your project already says about branches, merge requests, deploy jobs and cleanup, wherever it contradicts the plugin: decision records first, then `CLAUDE.md`, `AGENTS.md`, guides, skills, hooks and permission rules. Otherwise Claude gets two contradictory sets of instructions, and a hook or a permission rule can block the plugin.
2. If Genie Code works in the project, copy the [text for Genie Code](#text-for-genie-code) into `AGENTS.md`.
3. Create `.claude/gitlab-flow.json`, as described in [Settings file](#settings-file). The plugin does nothing without it.
4. Install the plugin, which adds it to `.claude/settings.json`:

   ```sh
   claude plugin marketplace add gino1902/claude-dbx-gitlab-flow
   claude plugin install gitlab-flow@claude-dbx-gitlab-flow --scope project
   ```

5. Commit, then merge the branch the way you do today. The plugin reads its settings from the branches on GitLab, so it cannot carry a change before they are there.

### Set up each clone

1. Update the clone, so that it holds `.claude/gitlab-flow.json`.
2. Run the two commands above, unless you have just done it in this clone. Each colleague runs both.
3. Check that you are signed in: `glab auth status`, then `databricks current-user me -p <your profile>`.
4. Start a new Claude Code session in the clone. A session that was already open does not see the plugin.
5. Ask Claude: "Run `gitlab-flow branch Bad_Name --worktree`". The answer must be `FAIL the name Bad_Name does not match branch_pattern`. It creates nothing, and shows that Claude finds the command and reads your settings. If your pattern accepts `Bad_Name`, use a name that it refuses.
6. If you work with Genie Code, give it the new rules. Merging them does not change your Databricks Git folder:
   - Ask Claude: "Put my Git folder on a new branch `<name>`". It starts from your target branch, so it holds the new `AGENTS.md`.
   - Open new Genie Code chats. An open chat may still follow the old rules.

If the setup changed skills that have evals in Genie Code, run those evals again after step 6.

### Carry a first change

Ask Claude for a small change, for example: "Start a branch to correct the typo in the guide, and take it to the merge request." Claude creates the branch, commits, pushes, and gives you the link. When it says that the request can be merged, click Merge. Claude sees it, starts the jobs that the change needs, and cleans up.

If the change is already pushed, say so: "feat/my-change is pushed, take it from there."

### Update

The plugin has no version number: each commit is a new version. Updates are manual by default, and take effect in the next session:

```sh
claude plugin update gitlab-flow@claude-dbx-gitlab-flow --scope project
```

## Settings file

Commit `.claude/gitlab-flow.json` in your project. The names below are invented.

```json
{
  "target_branch": "develop",
  "branch_pattern": "^(feat|fix|docs)/[a-z0-9-]+$",
  "worktree_root": "../my-project-worktrees",
  "checks": ["sh", "scripts/checks.sh"],
  "title_check": ["sh", "scripts/check_title.sh", "{title_file}"],
  "databricks_profile": "my-dev-profile",
  "runs": {
    "sales": ["deploy_sales_dev", "run_sales_dev"],
    "stock": ["deploy_stock_dev", "run_stock_dev"]
  }
}
```

| Key | Meaning |
| :- | :- |
| `target_branch` | The branch that changes start from and merge into |
| `branch_pattern` | The names that the plugin handles, as a Python regular expression for the whole name. Leave out your protected branches |
| `worktree_root` | Where the worktrees go, relative to the main clone |
| `checks` | The command that checks a pushed branch. It runs in a temporary worktree, and any exit code but 0 is a failure |
| `title_check` | Optional. The command that checks the title of the merge request. `{title_file}` becomes the path of a file that holds the title |
| `databricks_profile` | The profile of the Databricks CLI that sees the Git folders |
| `runs` | For each bundle, its deploy job, then the job that follows it. After a merge, a job that is not listed is never started, so list your development jobs only. On an open merge request, this list does not apply: `--retry` can rerun any failed job of its pipeline, when you ask for it |

`branch` and `clean` read the file of the work tree you run them from. `check` and `mr` read the one of the pushed branch, and `run` the one of the merge commit, so the list of jobs is always one that somebody has merged.

This file guards against mistakes. Your security boundary is still GitLab's protected branches and environments.

## Commands

Claude runs these for you. Each one ends with a line that starts with an outcome word, and none of them merges.

| Command | Outcomes |
| :- | :- |
| `gitlab-flow branch <name> --worktree` or `--folder` | PLACED, BUSY, FAIL |
| `gitlab-flow check <branch>` | PASS, FAIL |
| `gitlab-flow mr <branch> --title <title> --description-file <path>` | CREATED, CHECKS_FAILED, REFUSED |
| `gitlab-flow watch <mr> [--seen <events>]` | READY, BLOCKED, MERGED, CLOSED, UNREACHABLE |
| `gitlab-flow run <mr> <job> [--removes <names>] [--retry]` | SUCCESS, FAIL, NEWER |
| `gitlab-flow clean <branch>` | CLEANED, IN USE |

The watch stops when you close the Claude Code session. Ask Claude to watch the request again in the next one.

## Text for Genie Code

Genie Code loads no plugin. Copy this text into the `AGENTS.md` of your project, and copy it again when it changes here.

```markdown
### Branches and merge requests (Genie Code)

Claude Code creates the branches, puts the Git folder on them, opens the merge requests, starts the development jobs after the merge and cleans up the merged branches. Genie Code does none of these steps.

* When a change needs a new branch, ask the user to have Claude Code create it. Do not create or switch a branch in the Git folder.
* When a change is finished, commit the files you changed, each given by its path, and no other file. Another owner can have unfinished files in the same folder. Do not ask for approval of these files.
* Push the branch, then say: "Pushed <branch>: <what changed>". The user passes this on to Claude Code.
* If the user pastes an error of the checks, correct the change, then commit and push again on the same branch.
* After the merge, do not push to that branch again. A correction is a new change, on a new branch.
```

## Tests

```sh
python3 -m unittest discover tests
```

The tests use real git on temporary repos, with fake `glab`, `databricks` and `open` commands that replay invented answers. They need no GitLab and no Databricks, and run with two invented projects.

## Licence

[MIT](LICENSE)
