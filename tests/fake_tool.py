#!/usr/bin/env python3
"""Stands in for glab, databricks and open: replays the answers of a test and records each call.

$FAKE/answers.json holds [pattern, [answer, ...]] pairs. The first pattern found in the call gives its
next answer, and the last answer stays. $FAKE/folder is the content of the Databricks Git folder.
"""
import json
import os
import re
import shutil
import sys

home = os.environ["FAKE"]
call = " ".join([os.path.basename(sys.argv[0])] + sys.argv[1:])
with open(os.path.join(home, "calls"), "a") as file:
    file.write(call.replace("\n", " ") + "\n")

if "workspace export" in call:
    path = sys.argv[3]
    if path in os.environ.get("FAKE_EXPORT_ERROR", ""):
        sys.exit("Error: the export has failed")
    source = os.path.join(home, "folder", path.split("/invented-repo/")[1])
    if not os.path.exists(source):
        sys.exit("Error: Path (%s) doesn't exist." % path)
    shutil.copy(source, sys.argv[sys.argv.index("--file") + 1])
    sys.exit()

path = os.path.join(home, "answers.json")
with open(path) as file:
    answers = json.load(file)
for pattern, replies in answers:
    if re.search(pattern, call):
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        with open(path, "w") as file:
            json.dump(answers, file)
        if isinstance(reply, dict) and "error" in reply:
            sys.exit(reply["error"])
        print(reply if isinstance(reply, str) else json.dumps(reply))
        sys.exit()
sys.exit("unexpected call: " + call)
