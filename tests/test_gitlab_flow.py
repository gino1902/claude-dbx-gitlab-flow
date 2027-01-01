"""Tests of bin/gitlab-flow: real git on temporary repos, invented GitLab and Databricks answers.

Run: python3 -m unittest discover tests
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "bin", "gitlab-flow")
sys.dont_write_bytecode = True
loader = importlib.machinery.SourceFileLoader("gitlab_flow", SCRIPT)
flow = importlib.util.module_from_spec(importlib.util.spec_from_loader("gitlab_flow", loader))
loader.exec_module(flow)

USER = "someone@example.com"
URL = "https://gitlab.example.com/group/invented-repo"
LOG = ("2030-01-01T10:00:00.000000Z 01O \x1b[32;1m$ databricks bundle deploy\x1b[0;m\n"
       "2030-01-01T10:00:01.000000Z 01E Files: 5 uploaded, 2 deleted\n"
       "%s2030-01-01T10:00:02.000000Z 01E Resources: 1 created, 0 changed, %d deleted, 4 unchanged\n"
       "2030-01-01T10:00:03.000000Z 00O \x1b[32;1mJob succeeded\x1b[0;m\n")


def log(*deleted, count=None, verb="Deleted"):
    lines = "".join("2030-01-01T10:00:01.500000Z 01E %s %s\n" % (verb, name) for name in deleted)
    return LOG % (lines, len(deleted) if count is None else count)


class Clock:
    """time.sleep and time.monotonic without the wait."""

    def __init__(self):
        self.now = 1000.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Base:
    """The tests, run once with each invented settings file."""

    settings = None
    check_file = None

    # --- The repos and the fakes ---

    def setUp(self):
        self.temp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.temp, ignore_errors=True)
        self.addCleanup(os.chdir, os.getcwd())
        self.fake = os.path.join(self.temp, "fake")
        tools = os.path.join(self.temp, "tools")
        os.makedirs(os.path.join(self.fake, "folder"))
        os.makedirs(tools)
        for tool in ("glab", "databricks", "open"):
            shutil.copy(os.path.join(HERE, "fake_tool.py"), os.path.join(tools, tool))
            os.chmod(os.path.join(tools, tool), 0o755)
        env = {"PATH": tools + os.pathsep + os.environ["PATH"], "FAKE": self.fake,
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.com",
               "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.com"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        self.clock = Clock()
        patch = mock.patch.object(flow, "time", self.clock)
        patch.start()
        self.addCleanup(patch.stop)

        self.target = self.settings["target_branch"]
        self.bundle, (self.deploy, self.job) = next(iter(self.settings["runs"].items()))
        self.remote = os.path.join(self.temp, "group", "invented-repo.git")
        self.clone = os.path.join(self.temp, "clone")
        self.git("init", "--quiet", "--bare", "-b", self.target, self.remote, cwd=self.temp)
        self.git("clone", "--quiet", self.remote, self.clone, cwd=self.temp)
        os.chdir(self.clone)
        self.git("checkout", "--quiet", "-b", self.target)
        self.write(".claude/gitlab-flow.json", json.dumps(self.settings))
        self.write(self.check_file, self.check_text)
        self.write(".gitignore", ".venv\n__pycache__/\nscratch/\n")
        self.write("a.txt", "one\n")
        self.start = self.commit("first")
        self.git("push", "--quiet", "origin", self.target)
        self.git("checkout", "--quiet", "--detach")
        self.answers = []

    def git(self, *args, cwd=None):
        return subprocess.run(("git",) + args, cwd=cwd, check=True, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8").stdout.strip()

    def write(self, path, text, root=None):
        path = os.path.join(root or os.getcwd(), path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as file:
            file.write(text)

    def commit(self, message, cwd=None):
        self.git("add", "-A", cwd=cwd)
        self.git("commit", "--quiet", "-m", message, cwd=cwd)
        return self.git("rev-parse", "HEAD", cwd=cwd)

    def answer(self, pattern, *replies):
        self.answers.append([pattern, list(replies)])

    def flow(self, *args):
        """Runs the command. Returns its outcome line and keeps the rest."""
        with open(os.path.join(self.fake, "answers.json"), "w") as file:
            json.dump(self.answers, file)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.code = flow.main(list(args))
        *details, line = out.getvalue().splitlines()
        self.details = "\n".join(details)
        return line

    def calls(self, text):
        path = os.path.join(self.fake, "calls")
        if not os.path.exists(path):
            return []
        with open(path) as file:
            return [call for call in file.read().splitlines() if text in call]

    def remote_sha(self, branch):
        return flow.remote_head(branch)

    def outcome(self, line, word, *facts):
        self.assertTrue(line.startswith(word + " "), line)
        for fact in facts:
            self.assertIn(fact, line)
        self.assertEqual(self.code, 1 if word in flow.STOPPED else 0)

    def push_branch(self, name="feat/one", files=(("b.txt", "two\n"),)):
        """A branch made and pushed by its owner from a worktree. Returns its path and commit."""
        path = os.path.join(self.temp, "wt", name)
        self.git("worktree", "add", "--quiet", "--no-track", "-b", name, path, "origin/" + self.target)
        for file, text in files:
            self.write(file, text, root=path)
        sha = self.commit("change", cwd=path)
        self.git("push", "--quiet", "origin", name, cwd=path)
        return path, sha

    def merge(self, sha):
        """What GitLab does on Merge: a merge commit on the remote target branch."""
        self.git("fetch", "--quiet", "origin")
        self.git("checkout", "--quiet", "--detach", "origin/" + self.target)
        self.git("merge", "--quiet", "--no-ff", "-m", "merge", sha)
        commit = self.git("rev-parse", "HEAD")
        self.git("push", "--quiet", "origin", "HEAD:refs/heads/" + self.target)
        self.git("checkout", "--quiet", "--detach", self.start)
        return commit

    def request(self, **values):
        return dict({"iid": 7, "state": "opened", "target_branch": self.target, "source_branch": "feat/one",
                     "sha": "5" * 40, "merge_commit_sha": None, "squash_commit_sha": None, "squash": True,
                     "detailed_merge_status": "ci_still_running", "has_conflicts": False,
                     "web_url": URL + "/-/merge_requests/7", "user": {"can_merge": True},
                     "references": {"full": "group/invented-repo!7"},
                     "head_pipeline": {"id": 50, "status": "running"}}, **values)

    @staticmethod
    def a_job(number, name, status, **values):
        ran = status not in ("created", "manual", "skipped")
        return dict({"id": number, "name": name, "status": status, "allow_failure": False,
                     "started_at": "2030-01-01T10:0%d:00.000Z" % (number % 10) if ran else None,
                     "finished_at": "2030-01-01T10:0%d:30.000Z" % (number % 10) if ran else None,
                     "failure_reason": None}, **values)

    # --- branch ---

    def test_branch_placed_in_a_worktree(self):
        line = self.flow("branch", "feat/one", "--worktree")
        path = os.path.normpath(os.path.join(self.clone, self.settings["worktree_root"], "feat/one"))
        self.outcome(line, "PLACED", path, "origin/" + self.target)
        self.assertEqual(self.git("rev-parse", "HEAD", cwd=path), self.start)
        self.assertEqual(self.git("branch", "--show-current", cwd=path), "feat/one")
        self.assertIsNone(self.remote_sha("feat/one"))

    def test_branch_root_is_that_of_the_main_clone_from_a_worktree(self):
        path, _ = self.push_branch()
        os.chdir(path)
        root = os.path.normpath(os.path.join(self.clone, self.settings["worktree_root"]))
        self.outcome(self.flow("branch", "feat/two", "--worktree"), "PLACED", root + "/feat/two")

    def test_branch_fail_on_its_name(self):
        for name in ("Bad_Name", self.target):
            self.outcome(self.flow("branch", name, "--worktree"), "FAIL", "branch_pattern")

    def test_branch_fail_if_it_exists_on_the_remote(self):
        self.push_branch()
        self.outcome(self.flow("branch", "feat/one", "--worktree"), "FAIL", "already exists")

    def test_settings_missing_or_wrong_is_a_fail_that_names_it(self):
        self.write(".claude/gitlab-flow.json", json.dumps(dict(self.settings, worktree_root=3)))
        self.outcome(self.flow("branch", "feat/one", "--worktree"), "FAIL", "worktree_root must be")
        values = dict(self.settings)
        del values["worktree_root"]
        self.write(".claude/gitlab-flow.json", json.dumps(values))
        self.outcome(self.flow("branch", "feat/one", "--worktree"), "FAIL", "no key worktree_root")
        os.remove(".claude/gitlab-flow.json")
        self.outcome(self.flow("branch", "feat/one", "--worktree"), "FAIL", "gitlab-flow.json is missing")
        self.assertEqual(self.git("branch", "--list", "feat/one"), "")

    def git_folder(self, *states, update=""):
        """A Git folder on feat/old, whose target branch has since changed a.txt and added new.txt."""
        _, self.old = self.push_branch("feat/old", [("mine.txt", "mine\n")])
        for path in ("a.txt", "mine.txt"):
            shutil.copy(os.path.join(self.temp, "wt", "feat/old", path), os.path.join(self.fake, "folder"))
        other = os.path.join(self.temp, "other")
        self.git("clone", "--quiet", self.remote, other)
        self.write("a.txt", "changed\n", root=other)
        self.write("new.txt", "new\n", root=other)
        self.tip = self.commit("target moves", cwd=other)
        self.git("push", "--quiet", "origin", "HEAD:refs/heads/" + self.target, cwd=other)
        self.git("remote", "set-url", "origin", "file://localhost" + self.remote)
        folder = {"id": 12, "path": "/Users/%s/invented-repo" % USER,
                  "url": "https://localhost" + self.remote, "branch": "feat/old", "head_commit_id": self.old}
        self.answer("current-user me", {"userName": USER})
        self.answer("repos list --path-prefix /Users", [
            folder, dict(folder, id=13, path="/Users/other@example.com/invented-repo"),
            dict(folder, id=14, url=URL + "-two.git")])
        state = {"error": {"error": "Error: no answer"}, "old": folder, "new": dict(folder, branch="feat/one", head_commit_id=self.tip),
                 "moved": dict(folder, head_commit_id="9" * 40)}
        self.answer("repos get 12", *[state[name] for name in states or ("old", "old", "new")])
        self.answer("repos update 12 --branch feat/one", update)

    def test_branch_placed_in_the_git_folder(self):
        self.git_folder()
        self.write("unrelated.txt", "not committed\n", root=os.path.join(self.fake, "folder"))
        self.outcome(self.flow("branch", "feat/one", "--folder"), "PLACED", "has left feat/old")
        self.assertEqual(self.remote_sha("feat/one"), self.tip)

    def test_branch_busy_gives_each_uncommitted_file(self):
        self.git_folder()
        folder = os.path.join(self.fake, "folder")
        self.write("a.txt", "being edited\n", root=folder)      # differs
        self.write("new.txt", "not committed\n", root=folder)   # not in the head
        os.remove(os.path.join(folder, "mine.txt"))             # deleted
        line = self.flow("branch", "feat/one", "--folder")
        self.outcome(line, "BUSY", "a.txt", "new.txt", "mine.txt")
        self.assertIsNone(self.remote_sha("feat/one"))
        self.assertEqual(self.calls("repos update"), [])

    def test_branch_folder_fail_deletes_the_remote_branch(self):
        refused = {"error": "Error: refused"}
        for states, update, fact in (
                (("old", "moved"), "", "has moved"), (("old", "old", "old"), refused, "Error: refused"),
                (("old", "old", "error"), "", "may be on feat/one")):
            with self.subTest(states=states):
                self.doCleanups()
                self.setUp()
                self.git_folder(*states, update=update)
                self.outcome(self.flow("branch", "feat/one", "--folder"), "FAIL", fact,
                             "just created, is deleted")
                self.assertIsNone(self.remote_sha("feat/one"))

    def during_update(self, error):
        """The update of the Git folder ends with this error."""
        call = flow.call

        def changed(*args, **options):
            if "update" in args:
                raise error
            return call(*args, **options)
        return mock.patch.object(flow, "call", changed)

    def test_branch_folder_placed_when_the_update_answers_too_late(self):
        self.git_folder()
        with self.during_update(flow.CallError("no answer in 120 s")):
            self.outcome(self.flow("branch", "feat/one", "--folder"), "PLACED")
        self.assertEqual(self.remote_sha("feat/one"), self.tip)

    def test_branch_folder_stopped_deletes_the_remote_branch(self):
        self.git_folder()
        with self.during_update(SystemExit(143)), self.assertRaises(SystemExit):
            self.flow("branch", "feat/one", "--folder")
        self.assertIsNone(self.remote_sha("feat/one"))

    def test_branch_folder_interrupted_deletes_the_remote_branch(self):
        self.git_folder()
        with self.during_update(KeyboardInterrupt()), self.assertRaises(KeyboardInterrupt):
            self.flow("branch", "feat/one", "--folder")
        self.assertIsNone(self.remote_sha("feat/one"))

    def test_branch_folder_fail_on_a_commit_that_was_not_pushed(self):
        self.git_folder("moved")
        self.outcome(self.flow("branch", "feat/one", "--folder"), "FAIL", "not in the local clone")

    def test_branch_folder_fail_on_an_export_error(self):
        self.git_folder()
        with mock.patch.dict(os.environ, FAKE_EXPORT_ERROR="/Users/%s/invented-repo/a.txt" % USER):
            self.outcome(self.flow("branch", "feat/one", "--folder"), "FAIL", "export of a.txt")
        self.assertIsNone(self.remote_sha("feat/one"))

    def test_branch_folder_fail_without_one_folder(self):
        self.answer("current-user me", {"userName": USER})
        self.answer("repos list", [])
        self.outcome(self.flow("branch", "feat/one", "--folder"), "FAIL", "0 Git folders")

    # --- check and mr ---

    def assert_no_worktree_left(self, number):
        self.assertEqual(len(flow.worktrees()), number)

    def test_check_pass(self):
        self.push_branch()
        self.outcome(self.flow("check", "feat/one"), "PASS", "feat/one")
        self.assert_no_worktree_left(2)

    def test_check_fail_gives_the_output(self):
        self.push_branch(files=[("broken", "")])
        self.outcome(self.flow("check", "feat/one"), "FAIL", "checks failed")
        self.assertIn("broken is not allowed", self.details)
        self.assert_no_worktree_left(2)

    def test_check_keeps_a_worktree_whose_disk_is_absent(self):
        path, _ = self.push_branch()
        os.rename(path, path + "-absent")
        self.flow("check", "feat/one")
        os.rename(path + "-absent", path)
        self.assertEqual(self.git("branch", "--show-current", cwd=path), "feat/one")

    def test_check_reads_the_settings_of_the_pushed_branch(self):
        self.push_branch(files=[(".claude/gitlab-flow.json", json.dumps({"target_branch": self.target}))])
        self.outcome(self.flow("check", "feat/one"), "FAIL", "pushed branch feat/one has no key checks")

    def mr(self, title="Added one"):
        self.write("description.md", "Text\n", root=self.temp)
        return self.flow("mr", "feat/one", "--title", title,
                         "--description-file", os.path.join(self.temp, "description.md"))

    def test_mr_created(self):
        self.push_branch()
        self.answer("mr create", URL + "/-/merge_requests/7")
        self.answer("mr list --source-branch feat/one --target-branch " + self.target, [self.request()])
        self.outcome(self.mr(), "CREATED", "!7 " + URL)
        call, = self.calls("mr create")
        for option in ("--squash-before-merge", "--remove-source-branch=false", "--yes",
                       "--target-branch " + self.target):
            self.assertIn(option, call)

    def test_mr_created_when_the_creation_answers_badly_but_the_request_exists(self):
        self.push_branch()
        self.answer("mr create", {"error": "timeout, or: another open merge request already exists"})
        self.answer("mr list", [self.request(squash=False)])
        self.outcome(self.mr(), "CREATED", "!7", "squash option is OFF")

    def test_mr_created_when_only_the_list_fails(self):
        self.push_branch()
        self.answer("mr create", URL + "/-/merge_requests/7")
        self.answer("mr list", {"error": "502"})
        self.outcome(self.mr(), "CREATED", "!7 " + URL)

    def test_mr_created_when_the_list_is_late(self):
        self.push_branch()
        self.answer("mr create", URL + "/-/merge_requests/7")
        self.answer("mr list", [])
        self.outcome(self.mr(), "CREATED", "!7 " + URL)

    def test_mr_refused_without_a_description_file(self):
        self.outcome(self.flow("mr", "feat/one", "--title", "x", "--description-file", "absent.md"),
                     "REFUSED", "absent.md does not exist")

    def test_mr_checks_failed_when_the_branch_moves_during_the_checks(self):
        path, _ = self.push_branch()
        run = flow.PushedBranch.run

        def push_after(pushed, *args):
            run(pushed, *args)
            self.git("commit", "-q", "--allow-empty", "-m", "late", cwd=path)
            self.git("push", "-q", "origin", "feat/one", cwd=path)
        with mock.patch.object(flow.PushedBranch, "run", push_after):
            self.outcome(self.mr(), "CHECKS_FAILED", "has moved")
        self.assertEqual(self.calls("mr create"), [])

    def test_mr_checks_failed(self):
        self.push_branch(files=[("broken", "")])
        self.outcome(self.mr(), "CHECKS_FAILED", "no merge request created")
        self.assertIn("broken is not allowed", self.details)
        self.assertEqual(self.calls("glab"), [])

    def test_mr_checks_failed_on_the_title(self):
        self.push_branch()
        if "title_check" in self.settings:
            self.outcome(self.mr("Bad title"), "CHECKS_FAILED", "title_check failed")
            self.assertEqual(self.calls("glab"), [])
        else:
            self.answer("mr create", URL + "/-/merge_requests/7")
            self.answer("mr list", [self.request()])
            self.outcome(self.mr("Bad title"), "CREATED")

    def test_mr_refused(self):
        self.push_branch()
        self.answer("mr create", {"error": "403 Forbidden"})
        self.answer("mr list", [])
        self.outcome(self.mr(), "REFUSED", "no merge request created", "403 Forbidden")

    def test_mr_refused_with_an_unknown_state(self):
        self.push_branch()
        self.answer("glab mr", {"error": "no route to host"})
        self.outcome(self.mr(), "REFUSED", "state unknown", "no route to host")

    # --- watch ---

    def test_watch_ready_opens_the_page_once(self):
        waiting = self.request()
        ready = self.request(detailed_merge_status="mergeable", head_pipeline={"id": 50, "status": "success"})
        merged = self.request(state="closed")
        self.answer("mr view 7", waiting, waiting, ready, ready, ready, merged)
        self.answer("pipelines/50/jobs", [self.a_job(1, "verify", "running")])
        self.answer("^open", "")
        line = self.flow("watch", "7")
        self.outcome(line, "READY", URL, "--seen ready:" + "5" * 40)
        self.outcome(self.flow_again("watch", "7", "--seen", line.split("--seen ")[1]), "CLOSED", "!7")
        self.assertEqual(self.calls("open -a"), ["open -a Google Chrome %s/-/merge_requests/7" % URL])

    def flow_again(self, *args):
        """Another command that goes on with the answers left."""
        with open(os.path.join(self.fake, "answers.json")) as file:
            self.answers = json.load(file)
        return self.flow(*args)

    def test_watch_ready_does_not_open_a_page_the_user_cannot_merge(self):
        self.answer("mr view 7", self.request(detailed_merge_status="mergeable", user={"can_merge": False},
                                              head_pipeline={"id": 50, "status": "success"}))
        self.outcome(self.flow("watch", "7"), "READY", "not opened")
        self.assertEqual(self.calls("open -a"), [])

    def test_watch_blocked_by_a_failed_job_told_once(self):
        self.answer("mr view 7", self.request(), self.request(), self.request(),
                    self.request(state="closed"))
        self.answer("pipelines/50/jobs", [self.a_job(1, "verify", "failed"),
                                          self.a_job(2, "optional", "failed", allow_failure=True)])
        self.answer("jobs/1/trace", "first\nthe cause\n")
        line = self.flow("watch", "7", "--seen", "ready:abc")
        self.outcome(line, "BLOCKED", "verify (job 1)", "--seen ready:abc,job:1")
        self.assertNotIn("optional", line)
        self.assertIn("the cause", self.details)
        self.outcome(self.flow_again("watch", "7", "--seen", "ready:abc,job:1"), "CLOSED")

    def test_watch_blocked_by_a_pipeline_that_ended_without_a_failed_job(self):
        for status in "failed", "canceled":
            with self.subTest(status=status):
                self.doCleanups()
                self.setUp()
                self.answer("mr view 7", *[self.request(detailed_merge_status="ci_must_pass", head_pipeline={
                    "id": 50, "status": status, "yaml_errors": "jobs:x is wrong"})] * 3,
                    self.request(state="closed"))
                self.answer("pipelines/50/jobs", [])
                self.outcome(self.flow("watch", "7"), "BLOCKED", "pipeline 50 is " + status,
                             "jobs:x is wrong", "--seen pipeline:50")
                self.outcome(self.flow_again("watch", "7", "--seen", "pipeline:50"), "CLOSED")

    def test_watch_ready_when_the_page_cannot_be_opened(self):
        self.answer("mr view 7", self.request(detailed_merge_status="mergeable", head_pipeline=None))
        call = flow.call

        def without_open(*args, **options):
            if args[0] == "open":
                raise flow.CallError("open is not installed")
            return call(*args, **options)
        with mock.patch.object(flow, "call", without_open):
            self.outcome(self.flow("watch", "7"), "READY", "could not be opened")

    def test_watch_merged_without_a_merge_commit(self):
        self.answer("mr view 7", self.request(state="merged"))
        self.outcome(self.flow("watch", "7"), "MERGED", "no merge commit")
        self.assertEqual(self.clock.now, 1000)

    def test_watch_blocked_by_a_conflict(self):
        self.answer("mr view 7", self.request(detailed_merge_status="checking", has_conflicts=True,
                                              head_pipeline=None),
                    self.request(detailed_merge_status="conflict", has_conflicts=True))
        self.outcome(self.flow("watch", "7"), "BLOCKED", "conflicts", "--seen conflict:" + "5" * 40)
        self.assertEqual(self.clock.now, 1010)

    def test_watch_merged(self):
        _, sha = self.push_branch()
        commit = self.merge(sha)
        self.answer("mr view 7", self.request(state="merged", sha=sha, merge_commit_sha=commit))
        self.outcome(self.flow("watch", "7"), "MERGED", "holds its commit " + commit[:12], "1 changed files")
        self.assertEqual(self.details, "b.txt")

    def test_watch_merged_but_absent_from_the_target(self):
        _, sha = self.push_branch()
        self.answer("mr view 7", self.request(state="merged", sha=sha, merge_commit_sha=sha))
        self.outcome(self.flow("watch", "7"), "MERGED", "does NOT hold")

    def test_watch_closed(self):
        self.answer("mr view 7", self.request(state="closed"))
        self.outcome(self.flow("watch", "!7"), "CLOSED", "!7")

    def test_watch_unreachable_after_ten_minutes_of_errors_in_a_row(self):
        error = {"error": "no route to host"}
        self.answer("mr view 7", *([error] * 30 + [self.request(head_pipeline=None)] + [error]))
        self.outcome(self.flow("watch", "7"), "UNREACHABLE", "no route to host", "--seen unreachable")
        self.assertEqual(self.clock.now, 1000 + 310 + 600)

    def test_watch_unreachable_is_told_once_per_outage(self):
        error = {"error": "no route to host"}
        self.answer("mr view 7", *([error] * 90 + [self.request(head_pipeline=None)] + [error]))
        self.outcome(self.flow("watch", "7", "--seen", "unreachable"), "UNREACHABLE", "--seen unreachable")
        self.assertEqual(self.clock.now, 1000 + 910 + 600)

    # --- run ---

    def merged(self, *jobs, needs=None, newer=(), **values):
        """A merged request whose pipeline 60 has these jobs, in one or several readings."""
        _, sha = self.push_branch()
        self.merged_commit = self.merge(sha)
        self.answer("mr view 7", self.request(
            state="merged", sha=sha, **dict({"merge_commit_sha": self.merged_commit}, **values)))
        ours = {"id": 60, "iid": 6, "source": "push", "sha": self.merged_commit}
        self.answer("pipelines.*sha=" + self.merged_commit, [ours])
        self.answer("order_by=id", [{"id": p} for p, _ in newer] + [{"id": 60}, {"id": 59}])
        for pipeline, its_jobs in newer:
            self.answer("pipelines/%s/jobs.include_retried=true" % pipeline, its_jobs)
        readings = jobs if jobs and isinstance(jobs[0], list) else [list(jobs)]
        self.answer("pipelines/60/jobs", *readings)
        needs = {self.job: [self.deploy]} if needs is None else needs
        nodes = [{"name": n, "needs": {"nodes": [{"name": x} for x in needs.get(n, [])]}}
                 for n in (self.deploy, self.job)]
        self.answer("graphql", {"data": {"project": {"pipeline": {"jobs": {
            "pageInfo": {"hasNextPage": False, "endCursor": "x"}, "nodes": nodes}}}}})

    def started(self):
        return [call.split("jobs/")[1] for call in self.calls("-X POST")]

    def test_run_success_of_a_deploy(self):
        """Rule 6: waits for the job to become manual, starts it, follows it to its end."""
        self.merged([self.a_job(1, self.deploy, "created")], [self.a_job(1, self.deploy, "manual")])
        self.answer("jobs/1/play", self.a_job(1, self.deploy, "pending"))
        self.answer("jobs/1/trace", log())
        self.answer("jobs/1$", self.a_job(1, self.deploy, "running"), {"error": "502"},
                    self.a_job(1, self.deploy, "success"))
        self.outcome(self.flow("run", "7", self.deploy), "SUCCESS", self.deploy, "no unexpected deletion")
        self.assertEqual(self.started(), ["1/play"])

    def test_run_rule_6_waits_for_the_pipeline_of_the_merge(self):
        self.merged(self.a_job(1, self.deploy, "manual"))
        pipelines = next(a for a in self.answers if "sha=" in a[0])
        pipelines[1].insert(0, [])
        self.answer("jobs/1/play", self.a_job(1, self.deploy, "pending"))
        self.answer("jobs/1/trace", log())
        self.answer("jobs/1$", self.a_job(1, self.deploy, "success"))
        self.outcome(self.flow("run", "7", self.deploy), "SUCCESS")

    def test_run_rule_6_waits_for_a_job_not_created_yet(self):
        self.merged([], [self.a_job(1, self.deploy, "running")])
        self.answer("jobs/1/trace", log())
        self.answer("jobs/1$", self.a_job(1, self.deploy, "success"))
        self.outcome(self.flow("run", "7", self.deploy), "SUCCESS")
        self.assertEqual(self.clock.now, 1010)

    def test_run_fail_when_gitlab_is_lost_after_the_start(self):
        self.merged(self.a_job(1, self.deploy, "running"))
        self.answer("jobs/1$", {"error": "no route to host"})
        self.outcome(self.flow("run", "7", self.deploy), "FAIL", "its end is unknown")
        self.assertEqual(self.clock.now, 1600)

    def test_run_rule_2_the_deploy_counts_without_needs(self):
        for status, fact in ("failed", "its status is failed"), ("running", "5 minutes"):
            with self.subTest(status=status):
                self.doCleanups()
                self.setUp()
                self.merged(self.a_job(1, self.deploy, status), self.a_job(2, self.job, "manual"), needs={})
                self.outcome(self.flow("run", "7", self.job), "FAIL", fact)
                self.assertEqual(self.started(), [])

    def test_run_rule_6_fails_after_five_minutes(self):
        self.merged(self.a_job(1, self.deploy, "created"))
        self.outcome(self.flow("run", "7", self.deploy), "FAIL", "5 minutes", "its status is created")
        self.assertEqual(self.clock.now, 1300)
        self.assertEqual(self.started(), [])

    def test_run_rule_1_newer(self):
        for status, fact in (("success", " deployed there"), ("failed", "NOT deployed"),
                             ("waiting_for_resource", "NOT deployed"), ("canceling", "NOT deployed"),
                             ("canceled", "NOT deployed")):
            with self.subTest(status=status):
                self.doCleanups()
                self.setUp()
                self.merged(self.a_job(1, self.deploy, "manual"),
                            newer=[(62, [self.a_job(3, self.deploy, "manual")]),
                                   (61, [self.a_job(2, self.deploy, status)])])
                self.outcome(self.flow("run", "7", self.deploy), "NEWER", "pipeline 61", self.bundle,
                             status, fact)
                self.assertEqual(self.started(), [])

    def test_run_rule_1_ignores_a_newer_deploy_that_never_started(self):
        never = [self.a_job(2, self.deploy, "canceled", started_at=None),
                 self.a_job(3, self.deploy, "manual"), self.a_job(4, "other", "success")]
        self.merged(self.a_job(1, self.deploy, "success"), newer=[(61, never)])
        self.answer("jobs/1/trace", log())
        self.outcome(self.flow("run", "7", self.deploy), "SUCCESS")

    def test_run_rule_2_a_need_has_not_succeeded(self):
        self.merged(self.a_job(1, self.deploy, "manual"), self.a_job(2, self.job, "skipped"))
        self.outcome(self.flow("run", "7", self.job), "FAIL", self.job + " needs " + self.deploy)
        self.assertEqual(self.started(), [])

    def test_run_rule_2_a_need_that_deleted_a_resource_has_not_succeeded(self):
        self.merged(self.a_job(1, self.deploy, "success"), self.a_job(2, self.job, "manual"))
        self.answer("jobs/1/trace", log("jobs.old"))
        self.outcome(self.flow("run", "7", self.job), "FAIL", "jobs.old")
        self.assertEqual(self.started(), [])

    def test_run_rule_3_follows_a_job_already_started(self):
        self.merged(self.a_job(1, self.deploy, "running"))
        self.answer("jobs/1/trace", log())
        self.answer("jobs/1$", self.a_job(1, self.deploy, "running"), self.a_job(1, self.deploy, "success"))
        self.outcome(self.flow("run", "7", self.deploy), "SUCCESS")
        self.assertEqual(self.started(), [])

    def test_run_rule_4_reports_a_job_that_has_succeeded(self):
        self.merged(self.a_job(1, self.deploy, "success"), self.a_job(2, self.job, "success"))
        self.answer("jobs/1/trace", log())
        self.outcome(self.flow("run", "7", self.job), "SUCCESS", self.job)
        self.assertEqual(self.started(), [])

    def test_run_rule_4_a_job_older_than_its_deploy_does_not_count(self):
        self.merged(self.a_job(3, self.deploy, "success"), self.a_job(2, self.job, "success"))
        self.answer("jobs/3/trace", log())
        self.answer("jobs/2/retry", self.a_job(5, self.job, "pending"))
        self.answer("jobs/5$", self.a_job(5, self.job, "success"))
        self.outcome(self.flow("run", "7", self.job), "SUCCESS", "job 5")

    def test_run_rule_4_a_running_job_older_than_its_deploy_does_not_count(self):
        deploy = self.a_job(3, self.deploy, "success")
        self.merged([deploy, self.a_job(2, self.job, "running")], [deploy, self.a_job(2, self.job, "success")])
        self.answer("jobs/3/trace", log())
        self.answer("jobs/2$", self.a_job(2, self.job, "success"))
        self.answer("jobs/2/retry", self.a_job(5, self.job, "pending"))
        self.answer("jobs/5$", self.a_job(5, self.job, "success"))
        self.outcome(self.flow("run", "7", self.job), "SUCCESS", "job 5")

    def test_run_rule_5_fail_then_retry(self):
        for status in ("failed", "canceled"):
            with self.subTest(status=status):
                self.doCleanups()
                self.setUp()
                self.merged(self.a_job(1, self.deploy, status, failure_reason="script_failure"))
                self.answer("jobs/1/trace", "the cause\n")
                self.outcome(self.flow("run", "7", self.deploy), "FAIL", status, "script_failure")
                self.assertIn("the cause", self.details)
                self.assertEqual(self.started(), [])
                self.answer("jobs/1/retry", self.a_job(5, self.deploy, "pending"))
                self.answer("jobs/5$", self.a_job(5, self.deploy, "success"))
                self.answer("jobs/5/trace", log())
                self.outcome(self.flow("run", "7", self.deploy, "--retry"), "SUCCESS", "job 5")

    def test_run_retry_follows_rule_1(self):
        self.merged(self.a_job(1, self.deploy, "failed"), newer=[(61, [self.a_job(2, self.deploy, "success")])])
        self.outcome(self.flow("run", "7", self.deploy, "--retry"), "NEWER")
        self.assertEqual(self.started(), [])

    def test_run_deletions(self):
        for text, removes, word, fact in (
                (log("jobs.old"), "", "FAIL", "jobs.old"),
                (log("jobs.old", "pipelines.b"), "jobs.old", "FAIL", "pipelines.b"),
                (log("jobs.old", "pipelines.b"), "jobs.old, pipelines.b", "SUCCESS", ""),
                (log("schemas.s", verb="Recreated"), "", "FAIL", "schemas.s"),
                (log(count=2), "", "FAIL", "names 0 of them"),
                ("no count\n", "", "FAIL", "no Resources: count")):
            with self.subTest(fact=fact, removes=removes):
                self.doCleanups()
                self.setUp()
                self.merged(self.a_job(1, self.deploy, "success"))
                self.answer("jobs/1/trace", text)
                self.outcome(self.flow("run", "7", self.deploy, "--removes", removes), word, fact)

    def test_run_refuses_a_job_that_is_not_listed(self):
        self.merged(self.a_job(1, "deploy_everywhere", "manual"))
        self.outcome(self.flow("run", "7", "deploy_everywhere"), "FAIL", "never started")

    def test_run_refuses_another_target(self):
        self.merged()
        self.git("push", "--quiet", "origin", self.merged_commit + ":refs/heads/elsewhere")
        self.answers[0][1][0]["target_branch"] = "elsewhere"
        self.outcome(self.flow("run", "7", self.deploy), "FAIL", "targets elsewhere")

    def test_run_on_an_open_request(self):
        self.answer("mr view 7", self.request())
        self.answer("pipelines/50/jobs", [self.a_job(1, "verify", "failed"), self.a_job(2, "fine", "success")])
        self.answer("jobs/1/retry", self.a_job(3, "verify", "pending"))
        self.answer("jobs/3$", self.a_job(3, "verify", "success"))
        self.outcome(self.flow("run", "7", "verify"), "FAIL", "not merged yet")
        self.outcome(self.flow("run", "7", "fine", "--retry"), "FAIL", "has not failed")
        self.assertEqual(self.started(), [])
        self.outcome(self.flow("run", "7", "verify", "--retry"), "SUCCESS", "still open")
        self.assertEqual(self.started(), ["1/retry"])

    def test_run_fail_after_a_retry_on_an_open_request(self):
        self.answer("mr view 7", self.request())
        self.answer("pipelines/50/jobs", [self.a_job(1, "verify", "failed")])
        self.answer("jobs/1/retry", self.a_job(3, "verify", "pending"))
        self.answer("jobs/3/trace", "the cause\n")
        self.answer("jobs/3$", self.a_job(3, "verify", "failed"))
        self.outcome(self.flow("run", "7", "verify", "--retry"), "FAIL", "job 3")
        self.assertIn("the cause", self.details)

    def test_run_fail_on_a_closed_request(self):
        self.answer("mr view 7", self.request(state="closed"))
        self.outcome(self.flow("run", "7", self.deploy, "--retry"), "FAIL", "!7 is closed")

    # --- clean ---

    def merged_branch(self, folders=None, opened=()):
        path, self.sha = self.push_branch()
        self.merge(self.sha)
        self.answer("mr list .*--merged .*--author=@me", [{"iid": 7, "sha": self.sha}])
        self.answer("mr list", list(opened))
        other = {"path": "/Users/x/other", "url": URL, "branch": "feat/one"}
        self.answer("repos list", [other] if folders is None else folders)
        return path

    def assert_kept(self, path):
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(self.git("rev-parse", "feat/one"), self.git("rev-parse", "HEAD", cwd=path))
        self.assertIsNotNone(self.remote_sha("feat/one"))

    def test_clean_cleaned(self):
        path = self.merged_branch()
        for file in (".venv/lib/x.py", "__pycache__/x.pyc"):
            self.write(file, "x", root=path)
        line = self.flow("clean", "feat/one")
        self.outcome(line, "CLEANED", "worktree", "local branch deleted", "remote branch deleted",
                     "main clone moved to origin/" + self.target)
        self.assertFalse(os.path.exists(path))
        self.assertIsNone(self.remote_sha("feat/one"))
        self.assertEqual(self.git("branch", "--list", "feat/one"), "")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.git("rev-parse", "origin/" + self.target))

    def test_clean_cleaned_again_when_nothing_is_left(self):
        self.merged_branch()
        self.flow("clean", "feat/one")
        self.outcome(self.flow("clean", "feat/one"), "CLEANED")

    def test_clean_leaves_a_main_clone_that_is_in_use(self):
        self.merged_branch()
        self.write("a.txt", "being edited\n")
        self.outcome(self.flow("clean", "feat/one"), "CLEANED", "uncommitted changes")
        self.assertEqual(self.git("rev-parse", "HEAD"), self.start)

    def test_clean_leaves_a_main_clone_on_a_branch_or_with_its_own_commit(self):
        for arrange, fact in ((("checkout", "-q", "-b", "mine"), "left on its branch"),
                              (("commit", "-q", "--allow-empty", "-m", "x"), "its commit is not in")):
            with self.subTest(fact=fact):
                self.doCleanups()
                self.setUp()
                self.merged_branch()
                self.git(*arrange)
                head = self.git("rev-parse", "HEAD")
                self.outcome(self.flow("clean", "feat/one"), "CLEANED", fact)
                self.assertEqual(self.git("rev-parse", "HEAD"), head)

    def test_clean_keeps_a_commit_made_while_it_works(self):
        path = self.merged_branch()
        keep = flow.files_to_keep

        def commit_after(tree):
            kept = keep(tree)
            self.git("commit", "-q", "--allow-empty", "-m", "late", cwd=tree)
            return kept
        with mock.patch.object(flow, "files_to_keep", commit_after):
            self.outcome(self.flow("clean", "feat/one"), "IN USE", "a new commit", "Already done: worktree")
        self.assertEqual(self.git("log", "-1", "--format=%s", "feat/one"), "late")
        self.assertIsNotNone(self.remote_sha("feat/one"))

    def test_clean_in_use_when_the_main_clone_is_on_the_branch(self):
        path = self.merged_branch()
        self.git("worktree", "remove", path)
        self.git("checkout", "-q", "feat/one")
        self.outcome(self.flow("clean", "feat/one"), "IN USE", "the main clone")

    def test_clean_in_use(self):
        ours = {"path": "/Users/x/repo", "url": None, "branch": "feat/one"}
        cases = {
            "holds 1 files that are not in git: new.txt": lambda p: self.write("new.txt", "x", root=p),
            "holds 1 files that are not in git: scratch/notes.md":
                lambda p: self.write("scratch/notes.md", "x", root=p),
            "the local branch is on": lambda p: self.git("commit", "-q", "--allow-empty", "-m", "x", cwd=p),
            "the remote branch is on": lambda p: self.git(
                "push", "-q", "origin", "+%s:refs/heads/feat/one" % self.start),
            "the current directory is inside": os.chdir,
            "a merge request is open": lambda p: self.answers.insert(0, ["mr list --source-branch feat/one --per", [[{"iid": 8}]]]),
            "no merged request of yours": lambda p: self.answers.insert(0, ["--merged", [[]]]),
            "Databricks lists no Git folder": lambda p: self.answers.insert(0, ["repos list", [[]]]),
            "no answer from Databricks": lambda p: self.answers.insert(
                0, ["repos list", [{"error": "no answer from Databricks"}]]),
            "the Git folder /Users/x/repo is on it": lambda p: self.answers.insert(
                0, ["repos list", [[dict(ours, url="https://localhost" + self.remote)]]]),
        }
        for reason, arrange in cases.items():
            with self.subTest(reason=reason):
                self.doCleanups()
                self.setUp()
                path = self.merged_branch()
                if "is on it" in reason:
                    self.git("remote", "set-url", "origin", "file://localhost" + self.remote)
                arrange(path)
                self.outcome(self.flow("clean", "feat/one"), "IN USE", reason)
                self.assert_kept(path)

    def test_clean_in_use_by_a_git_folder_with_another_host_in_its_url(self):
        folder = {"path": "/Users/x/repo", "url": "https://other.example.com" + self.remote, "branch": "feat/one"}
        path = self.merged_branch([folder])
        self.outcome(self.flow("clean", "feat/one"), "IN USE", "the Git folder /Users/x/repo is on it")
        self.assert_kept(path)

    def test_clean_in_use_on_a_name_it_does_not_handle(self):
        self.outcome(self.flow("clean", self.target), "IN USE", "branch_pattern")


class FirstProject(Base, unittest.TestCase):
    settings = {
        "target_branch": "trunk",
        "branch_pattern": "^(feat|fix)/[a-z0-9-]+$",
        "worktree_root": "../trees",
        "checks": ["sh", "verify.sh"],
        "title_check": ["grep", "-q", "^Added", "{title_file}"],
        "databricks_profile": "invented",
        "runs": {"apples": ["ship_apples", "start_apples"], "pears": ["ship_pears", "start_pears"]},
    }
    check_file = "verify.sh"
    check_text = "if [ -e broken ]; then echo 'broken is not allowed'; exit 1; fi\n"


class SecondProject(Base, unittest.TestCase):
    settings = {
        "target_branch": "release/next",
        "branch_pattern": "^(feat|topic)/[a-z-]+$|^topic-[0-9]+$",
        "worktree_root": "../other/place",
        "checks": [sys.executable, "tools/lint.py"],
        "databricks_profile": "another",
        "runs": {"billing": ["billing-up", "billing-go"]},
    }
    check_file = "tools/lint.py"
    check_text = "import os, sys\nif os.path.exists('broken'):\n    sys.exit('broken is not allowed')\n"


class CommandLine(unittest.TestCase):
    def test_help_of_each_command(self):
        for command in ([], ["branch"], ["check"], ["mr"], ["watch"], ["run"], ["clean"]):
            result = subprocess.run([SCRIPT] + command + ["--help"], stdout=subprocess.PIPE)
            self.assertEqual(result.returncode, 0)

    def test_same_repo(self):
        for url in ("git@git.example.com:Group/Repo.git", "https://me@git.example.com/group/repo",
                    "ssh://git@git.example.com:2222/group/repo.git/"):
            self.assertEqual(flow.same_repo(url), ("git.example.com", "group/repo"))


if __name__ == "__main__":
    unittest.main()
