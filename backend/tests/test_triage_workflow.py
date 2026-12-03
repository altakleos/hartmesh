"""Replay the trusted label workflow against GitHub-shaped metadata only."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = yaml.safe_load((Path(__file__).resolve().parents[2] / ".github/workflows/triage.yml").read_text(encoding="utf-8"))
JOBS = WORKFLOW["jobs"]


def test_trigger_confines_fork_metadata_to_trusted_actions():
    events = WORKFLOW[True]
    assert set(events) == {"workflow_run", "schedule", "pull_request_review", "issues"}
    assert events["workflow_run"] == {"workflows": ["Pull request checks"], "types": ["requested"]}
    assert events["issues"]["types"] == ["opened"] and events["pull_request_review"]["types"] == ["submitted"]
    assert WORKFLOW["permissions"] == {}
    assert "matrix.number" in JOBS["pr-labels"]["concurrency"]["group"]
    for job in JOBS.values():
        for step in job["steps"]:
            assert re.fullmatch(r"actions/github-script@[0-9a-f]{40}", step["uses"])
            assert "${{" not in step["with"]["script"]


@pytest.mark.parametrize(
    ("job", "permissions"),
    [
        ("select-prs", {"pull-requests": "read"}),
        ("pr-labels", {"pull-requests": "write"}),
        ("reviewing", {"pull-requests": "write"}),
        ("issue-triage", {"issues": "write"}),
    ],
)
def test_job_token_matches_the_github_resource_being_labeled(job, permissions):
    assert JOBS[job]["permissions"] == permissions


def replay(job, data):
    if shutil.which("node") is None:
        pytest.skip("Workflow replay requires Node.js")
    source = JOBS[job]["steps"][0]["with"]["script"]
    js = """
const input = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const calls = [], labels = [];
const list = async (query) => {
  calls.push({list:query});
  return {data:input.pages[query.page || 1], headers:{link:input.link || ''}};
};
const github = {
  paginate: async (method, query) => (await method(query)).data,
  rest: {
    pulls: {list, get:async () => ({data:input.live}), listFiles:async () => ({data:[{filename:'docs/fix.md',additions:1}]})},
    issues: {listLabelsOnIssue:async () => ({data:(input.current || []).map(name => ({name}))}),
      addLabels:async query => labels.push(...query.labels), removeLabel:async query => labels.push('-' + query.name)}
  }
};
Date.now = () => input.now || 0;
const context = {repo:{owner:'base',repo:'repo'}, eventName:input.event, payload:{repository:{id:7}, workflow_run:input.run}};
new AsyncFunction('github','context','core',input.source)(github,context,{info(){}}).then(result => {
  console.log(JSON.stringify({result,calls,labels}));
}).catch(error => { console.error(error); process.exitCode=1; });
"""
    result = subprocess.run(["node", "-e", js], input=json.dumps({"source": source, **data}), env={**os.environ, "PR_NUMBER": "31", "GITHUB_REPOSITORY_ID": "7"}, capture_output=True, text=True, timeout=10, check=True)
    return json.loads(result.stdout)


RUN = {"path": ".github/workflows/pr-gate.yml", "event": "pull_request", "repository": {"id": 7}, "head_repository": {"id": 9, "owner": {"login": "fork"}}, "head_branch": "topic", "head_sha": "b" * 40, "pull_requests": []}


def pull(number=31, **fields):
    return {"number": number, "state": "open", "draft": False, "base": {"repo": {"id": 7}}, "head": {"ref": "topic", "sha": RUN["head_sha"], "repo": {"id": 9}}, "user": {"type": "User"}, "author_association": "FIRST_TIMER", **fields}


def test_requested_fork_without_associations_uses_live_repository_branch_and_revision():
    rows = [
        pull(),
        pull(32, draft=True),
        pull(33, head={"repo": {"id": 6}, "ref": "topic", "sha": RUN["head_sha"]}),
        pull(34, head={"repo": {"id": 9}, "ref": "old", "sha": RUN["head_sha"]}),
        pull(35, head={"repo": {"id": 9}, "ref": "topic", "sha": "a" * 40}),
        pull(36, base={"repo": {"id": 5}}),
    ]
    value = replay("select-prs", {"event": "workflow_run", "run": RUN, "pages": {1: rows}})
    assert value["result"] == [31] and value["calls"][0]["list"]["head"] == "fork:topic"


@pytest.mark.parametrize("changed", [{"event": "push"}, {"path": ".github/workflows/other.yml"}, {"repository": {"id": 18}}, {"head_repository": None}])
def test_unrelated_runs_cannot_select_a_pull_request(changed):
    assert replay("select-prs", {"event": "workflow_run", "run": RUN | changed}) == {"result": [], "calls": [], "labels": []}


def test_scheduled_sweep_rotates_pages_and_bounds_its_requests():
    link = '<https://api.github.com/repositories/7/pulls?page=2>; rel="next", <https://api.github.com/repositories/7/pulls?page=3>; rel="last"'
    pages = {1: [pull(11)], 2: [pull(22, draft=True), pull(23)], 3: [pull(34)]}
    for slot, expected in enumerate(([11], [23], [34], [11])):
        value = replay("select-prs", {"event": "schedule", "pages": pages, "link": link, "now": 4 * 60 * 60 * 1000 * slot})
        assert value["result"] == expected and len(value["calls"]) <= 2
        assert all(call["list"]["state"] == "open" and call["list"]["per_page"] <= 20 for call in value["calls"])


@pytest.mark.parametrize("changed", [{"draft": True}, {"state": "closed"}, {"head": {"repo": {"id": 9}, "ref": "topic", "sha": "a" * 40}}])
def test_writer_rechecks_draft_closure_and_superseded_source_before_labeling(changed):
    assert replay("pr-labels", {"event": "workflow_run", "run": RUN, "live": pull(**changed)})["labels"] == []


def test_recovered_opening_labels_preserve_maintainer_labels_and_first_contributor():
    def labels(pr, current):
        return replay("pr-labels", {"event": "schedule", "live": pr, "current": current})["labels"]

    assert set(labels(pull(), ["priority", "area:ci"])) == {"-area:ci", "first-time-contributor", "size/XS", "risk:low", "area:docs"}
    assert "first-time-contributor" not in labels(pull(user={"type": "Bot"}), [])
    assert labels(pull(), ["priority", "size/XS", "risk:low", "area:docs", "first-time-contributor"]) == []
