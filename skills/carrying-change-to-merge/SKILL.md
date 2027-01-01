---
name: carrying-change-to-merge
description: Carries a change from a new branch to its merge in GitLab, its allowed deploy jobs and its cleanup, with the gitlab-flow command. Use it only in a repo that holds .claude/gitlab-flow.json, and there use it every time a change needs a branch, a working repo or the Databricks Git folder must move to a branch, a branch has been pushed, a merge request must be created, watched or retried, a deploy job must follow a merge, or a merged branch must be cleaned up, even if the user only says "start a branch", "it is pushed", "open the MR", "retry" or "clean up". Not for repos without that file, nor for a merge request that somebody else carries.
---

# Carrying a change to its merge

In GitLab, the user only clicks Merge. You do every other step with the `gitlab-flow` command, so that each change goes through the same steps, and so that the user never has to report what GitLab shows.

- The owner is whoever makes the change in the working repo: you, a developer, or Genie Code in the Databricks Git folder.
- The working repo is a local git worktree, or the Databricks Git folder.

## Rules

- The last line of each `gitlab-flow` command is an outcome word, then the facts. Details, such as an error output or the end of a log, are above it. Each task has a table that gives, for every outcome, the message to send and what to do next.
- Run `mr`, `watch` and `run` as background Bash commands, one call each, and do not poll them. Their end wakes you. `watch` and `run` can last for hours.
- If a command ends without an outcome word, start the same command again once. If it happens again, or if `gitlab-flow` is not found, tell the user and stop. Do not do the step by hand with `git`, `glab`, `databricks` or a browser: the command holds the checks that protect uncommitted work and newer deploys.
- If a permission rule or a hook blocks a command, name that rule to the user and stop.
- Use `run --retry` only when the user has just asked to retry that job. A cause that looks temporary is not a request.
- Never merge. The merge is the user's approval.
- After a merge, start only the jobs listed in `runs` of `.claude/gitlab-flow.json`, and never add a job there to be able to start it. If a change needs another job, name it to the user, who decides.
- Start at the task that fits the state of the change. For a branch already pushed, that is task 2.2. For a merge request already open or merged, that is task 2.3: its number comes from the CREATED line or from the user. Ask for it if you do not have it, because a guessed number can be somebody else's request.

## Phase 1: the change is pushed on its own branch

### Task 1.1: put the working repo on a new branch

- Choose a name that matches `branch_pattern`. Ask the user only if the name or the type of the change is unclear.
- Use `--folder` when Genie Code makes the change, and `--worktree` otherwise.

1. Run `gitlab-flow branch <name> --worktree` (or `--folder`).
2. Send the user the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| PLACED | The branch and where it is | Task 1.2. If a merged branch was waiting for its cleanup, or if the folder has just left one, do task 4.1 for it too |
| BUSY | The names of the uncommitted files. Nothing has moved | Wait for the user |
| FAIL | The cause | Step 1 again only if you can correct the cause yourself, for example the name. Otherwise stop |

Result: PLACED, and the user knows the branch.

### Task 1.2: push the change

- The owner does this task. When the owner is not you, wait until they, or the user for them, say that the change is pushed.
- Commit only the files you changed, each given by its path, without asking for approval. Another owner can have unfinished files in the same place.

1. Commit the files.
2. Push the branch.
3. Say that the change is pushed.

Result: the remote branch holds the change.

## Phase 2: the change is merged

### Task 2.1: check the pushed branch early

- This task is optional: `mr` runs the same checks. Use it when somebody wants their result before the merge request is ready to be written.

1. Run `gitlab-flow check <branch>`.
2. Send the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| PASS | To the user: the checks pass | Task 2.2 |
| FAIL | To the owner: the error | Task 1.2, when the owner has corrected |

Result: PASS.

### Task 2.2: create the merge request

- The title becomes the commit on the target branch, so it follows the project's rule for commit messages.
- The description says what changes, why, and how it was checked. It goes in a temporary file outside the repo.
- An error for Genie Code is a text that the user can paste in its chat: the error, then what is expected.

1. Write the description file.
2. Run `gitlab-flow mr <branch> --title "<title>" --description-file <path>`.
3. Send the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| CREATED | To the user: the link. If the line says that the squash option is off, ask them to tick it before the merge | Task 2.3, in the same turn |
| CHECKS_FAILED | To the owner: the error. If the line only says that the branch has moved, send nothing and do step 2 again | Task 1.2, when the owner has corrected. If that is you, correct it now |
| REFUSED | To the user: GitLab's cause. If the state is unknown, say that the request may exist | Stop |

Result: CREATED, and the user has the link.

### Task 2.3: watch the merge request to its end

- From the second start on, add the `--seen` value that the last outcome line gives after `Next:`, copied as it is. Without it, `watch` tells the same event again at once, in a loop.

1. Run `gitlab-flow watch <number>` in the background, with `--seen <events>` from the second start on.
2. Send the user the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| READY | One line: the request can be merged | Step 1 |
| BLOCKED | The cause, and whether the change or GitLab seems at fault | Step 1. If the change is at fault, its owner corrects it with task 1.2 and GitLab checks again. If the user says "retry", do task 2.4 while the watch goes on |
| UNREACHABLE | GitLab does not answer | Step 1 |
| CLOSED | The request was closed without a merge | Stop. Do not clean: nothing was merged |
| MERGED | One line: the change is merged | Task 3.1. If the line says that the target branch does NOT hold the commit, or that there is no merge commit, say so and stop |

Result: the request is merged or closed, and the user knows.

### Task 2.4: rerun a failed job of the open request

- Only on the user's word.

1. Run `gitlab-flow run <number> <job> --retry` in the background.
2. Send the user the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| SUCCESS | The job has passed | Nothing. The request is still open, and the watch of task 2.3 goes on |
| FAIL | The cause | Nothing. The watch of task 2.3 goes on |

Result: the user knows how the job ended.

## Phase 3: the merged change is deployed

### Task 3.1: find the jobs that the change needs

- The files that the merge changed are listed above the MERGED line.
- Keep only the jobs of `runs` that these files need. The order is: the jobs that a deploy has in its `needs`, the deploy, then the job that follows it.
- When the change touches a bundle and another bundle that reads its tables, deploy and run the first one before the second, even if `needs` does not say so.

1. Read the pipeline file with `git show origin/<target>:.gitlab-ci.yml`. Your work tree can be older than the merge.
2. Read `runs` with `git show origin/<target>:.claude/gitlab-flow.json`.
3. Tell the user in one line the jobs you will start, or that the change needs none.

Next: task 3.2, or task 4.1 if there is no job.

Result: an ordered list of jobs, or none.

### Task 3.2: run the jobs in order

- If the change removes resources from a bundle, or makes Databricks recreate them, name them with `--removes`, for example `--removes jobs.old_import,pipelines.old`. Give the same value for every job of the list. Name only what the change itself removes: a name added to make a FAIL go away hides a lost resource.

1. Run `gitlab-flow run <number> <job>` in the background, for the next job of the list.
2. Send the user the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| SUCCESS | After the last job only: the result | Step 1 for the next job. After the last one, task 4.1 |
| FAIL | The cause | Start no other job. Task 4.1. If the user says "retry", step 1 for the same job with `--retry`. A correction is a new change, from task 1.1 |
| NEWER | The pipeline that carries the bundle, and whether the bundle is deployed there | Start no other job. Task 4.1 |

Result: no job of the list is left to start, and the user knows how the last one ended.

## Phase 4: nothing of the change is left behind

### Task 4.1: clean up the merged branch

- Do it once the request is merged and none of its jobs is running, whatever their result. It needs no approval.
- Run it from a directory outside the worktree of that branch.
- Do not delete files or move a folder to free the branch.

1. Run `gitlab-flow clean <branch>`.
2. Send the user the message of the outcome.

| Outcome | Message | Next |
| :- | :- | :- |
| CLEANED | One line: the branch is cleaned up | Go on with the work already asked for |
| IN USE | The reason, once | Leave the branch. Run step 1 again only after the next PLACED, or when the user asks |

Result: CLEANED, or the user knows why the branch stays.
