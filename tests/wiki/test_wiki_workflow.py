from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WIKI = ROOT / ".github" / "workflows" / "wiki.yml"
CICD = ROOT / ".github" / "workflows" / "cicd.yml"


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def _on(data: dict) -> dict:
    value = data.get("on", data.get(True))
    return value if isinstance(value, dict) else {}


def test_wiki_workflow_uses_github_hosted_and_skips_unset_secrets() -> None:
    data = yaml.safe_load(WIKI.read_text(encoding="utf-8"))
    push = _on(data).get("push", {})
    if push.get("branches") != ["main"]:
        _fail("wiki workflow push must be main only")
    paths = push.get("paths") or []
    if "docs/**" not in paths:
        _fail("wiki push must watch docs/")
    if "**/AGENTS.md" not in paths:
        _fail("wiki push must watch AGENTS.md")
    if "**/*.md" in paths:
        _fail("wiki must not rebuild on every md (README/DESIGN/.cursor are out of scope)")
    job = data["jobs"]["build"]
    if job.get("runs-on") != "ubuntu-latest":
        _fail("wiki must run on ubuntu-latest, not self-hosted")
    if "self-hosted" in str(job.get("runs-on")):
        _fail("wiki must not use self-hosted runners")
    env = job.get("env") or {}
    if env.get("CLOUDFLARE_API_TOKEN") != "${{ secrets.CLOUDFLARE_API_TOKEN }}":
        _fail("missing CLOUDFLARE_API_TOKEN secret mapping")
    if env.get("CLOUDFLARE_ACCOUNT_ID") != "${{ secrets.CLOUDFLARE_ACCOUNT_ID }}":
        _fail("missing CLOUDFLARE_ACCOUNT_ID secret mapping")
    if env.get("CLOUDFLARE_PAGES_PROJECT") != "${{ vars.CLOUDFLARE_PAGES_PROJECT }}":
        _fail("project name must come from GitHub variable")
    steps = {step.get("name"): step for step in job["steps"]}
    skip = steps.get("Skip deploy (secrets unset)")
    deploy = steps.get("Deploy")
    if skip is None or deploy is None:
        _fail("need skip and deploy steps")
    if "CLOUDFLARE_API_TOKEN == ''" not in str(skip.get("if")):
        _fail("skip step must detect empty token")
    if "CLOUDFLARE_PAGES_PROJECT == ''" not in str(skip.get("if")):
        _fail("skip step must detect empty project variable")
    deploy_if = str(deploy.get("if"))
    if "CLOUDFLARE_API_TOKEN != ''" not in deploy_if:
        _fail("deploy must require token")
    run = deploy.get("run") or ""
    if "wrangler" not in run or "pages deploy" not in run:
        _fail("deploy must call wrangler pages deploy")
    if "--commit-dirty=true" not in run:
        _fail("deploy must pass --commit-dirty so generated site/ does not block upload")
    build = next(s for s in job["steps"] if s.get("name") == "Build")
    if "mkdocs build --strict" not in (build.get("run") or ""):
        _fail("build step must run mkdocs build --strict")


def test_cicd_runners_and_ignores_md() -> None:
    data = yaml.safe_load(CICD.read_text(encoding="utf-8"))
    jobs = data["jobs"]
    test_runs_on = str(jobs["test-shard"].get("runs-on"))
    if "vars.CI_TEST_RUNNER ||" not in test_runs_on or "'ubuntu-latest'" not in test_runs_on or "self-hosted" in test_runs_on:
        _fail("CI/CD test-shard job must default to ubuntu-latest unless CI_TEST_RUNNER is set")
    if jobs["test"].get("runs-on") != "ubuntu-latest":
        _fail("CI/CD test job must run on ubuntu-latest")
    if jobs["lint"].get("runs-on") != "ubuntu-latest":
        _fail("CI/CD lint job must run on ubuntu-latest")
    for name in ("release", "deploy"):
        if "self-hosted" not in jobs[name].get("runs-on", []):
            _fail(f"CI/CD {name} job must stay on self-hosted")
    push = _on(data)["push"]
    assert "paths-ignore" not in push and push["paths"][:4] == ["**", "!**/*.md", "!docs/**", "!.claude/memory/**"]
    pr = _on(data).get("pull_request", {})
    if "paths" in pr or "paths-ignore" in pr:
        _fail("CI/CD pull_request must run on every change so Test / Lint can be required checks")


def test_markdown_read_at_runtime_is_deployed_on_its_own() -> None:
    read = {path.relative_to(ROOT).as_posix()
            for top in ("app", "mcp", "jobs", "analyzer") for path in (ROOT / top).rglob("*.md")
            if any(f'"{path.name}"' in code.read_text(encoding="utf-8")
                   for base in ("app", "mcp", "jobs", "analyzer") for code in (ROOT / base).rglob("*.py"))}
    assert {"app/fin_model/guide.md", "analyzer/agent_forecast/prompt.md"} <= read
    assert read <= set(_on(yaml.safe_load(CICD.read_text(encoding="utf-8")))["push"]["paths"][4:])


def _jobs() -> dict:
    return yaml.safe_load(CICD.read_text(encoding="utf-8"))["jobs"]


def _step(job: dict, name: str) -> dict:
    return next(step for step in job["steps"] if step.get("name") == name)


def _lookup(tmp_path: Path, gh: str) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(f"#!/usr/bin/env bash\n{gh}\n", encoding="utf-8")
    (bin_dir / "gh").chmod(0o755)
    output = tmp_path / "output"
    output.touch()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_REPOSITORY": "o/r",
    }
    subprocess.run(["bash", "-e", "-c", _step(_jobs()["tested"], "Look up")["run"]], cwd=ROOT, env=env, check=True)
    return output.read_text(encoding="utf-8")


def _artifact(*, expired: bool = False, head: int | None = 1, base: int | None = 1) -> dict:
    return {"expired": expired, "workflow_run": {"head_repository_id": head, "repository_id": base}}


def test_cicd_skips_tests_only_for_a_known_tree_on_push() -> None:
    jobs = _jobs()
    tested = jobs["tested"]
    if tested.get("if") != "github.event_name == 'push'":
        _fail("CI/CD tested must run on push only, so a pull request always runs its tests")
    if tested.get("outputs") != {"known": "${{ steps.lookup.outputs.known }}"}:
        _fail("CI/CD tested must publish known from the lookup")
    if tested.get("permissions") != {"contents": "read", "actions": "read"}:
        _fail("CI/CD tested needs actions: read and nothing that writes")
    shard = jobs["test-shard"]
    if shard.get("needs") != ["tested"] or shard.get("if") != "${{ !cancelled() && needs.tested.outputs.known != 'true' }}":
        _fail("CI/CD test-shard must run unless the tree is known to have passed")


@pytest.mark.skipif(shutil.which("jq") is None, reason="jq が要る")
@pytest.mark.parametrize(("artifacts", "known"), [
    ([], False),
    ([_artifact()], True),
    ([_artifact(expired=True)], False),
    ([_artifact(head=2)], False),
    ([_artifact(head=None)], False),
    ([_artifact(head=None, base=None)], False),
    ([_artifact(head=2), _artifact()], True),
])
def test_cicd_trusts_only_live_records_from_this_repository(tmp_path: Path, artifacts: list[dict], known: bool) -> None:
    body = tmp_path / "body.json"
    body.write_text(json.dumps({"artifacts": artifacts}), encoding="utf-8")
    found = _lookup(tmp_path, f'[ "$1" = api ] && [ "$3" = --jq ] && exec jq -r "$4" {body}')
    assert found == ("known=true\n" if known else "")


@pytest.mark.parametrize("gh", ["exit 1", "echo '{\"message\":\"Not Found\"}'; exit 1", "echo true; exit 1", ":"])
def test_cicd_runs_tests_when_the_lookup_fails(tmp_path: Path, gh: str) -> None:
    assert _lookup(tmp_path, gh) == ""


def test_cicd_records_the_name_that_it_looks_up() -> None:
    jobs = _jobs()
    if "actions/artifacts?name=tested-tree-$tree" not in _step(jobs["tested"], "Look up")["run"]:
        _fail("CI/CD tested must look up tested-tree-<hash>")
    record = jobs["test"]["steps"][-1]
    if record["with"]["name"] != "tested-tree-${{ steps.tree.outputs.tree }}":
        _fail("CI/CD test must record tested-tree-<hash> as its last step, after every check")
    if "always()" in str(record.get("if")) or "failure()" in str(record.get("if")):
        _fail("CI/CD test must not record a tree that failed")
    for run in (_step(jobs["tested"], "Look up")["run"], _step(jobs["test"], "Tree")["run"]):
        if "git rev-parse 'HEAD^{tree}'" not in run:
            _fail("CI/CD must name the record by the hash of the checked out tree")


def test_cicd_release_and_deploy_require_test_and_lint_success() -> None:
    jobs = _jobs()
    for name in ("release", "deploy"):
        cond = str(jobs[name].get("if"))
        if not {"test", "lint"} <= set(jobs[name].get("needs", [])):
            _fail(f"CI/CD {name} must wait for test and lint")
        for need in ("test", "lint"):
            if f"&& needs.{need}.result == 'success'\n" not in cond or f"needs.{need}.result == 'skipped'" in cond:
                _fail(f"CI/CD {name} must require {need} success and not accept skipped")
        if "always()" not in cond and "!cancelled()" not in cond:
            _fail(f"CI/CD {name} if needs a status function to run after a skipped shard")


def test_cicd_test_fails_when_a_shard_does_not_pass() -> None:
    jobs = _jobs()
    if jobs["test"].get("needs") != ["tested", "test-shard"] or jobs["test"].get("if") != "${{ !cancelled() }}":
        _fail("CI/CD test must wait for every shard and always report")
    gate = jobs["test"]["steps"][0]
    if gate.get("if") != "needs.test-shard.result != 'success' && needs.tested.outputs.known != 'true'":
        _fail("CI/CD test may pass without the shards only for a known tree")
    if "exit 1" not in gate.get("run", ""):
        _fail("CI/CD test must fail, not skip, when a shard fails")
    skipped = (
        "needs.tested.outputs.known != 'true'",
        "github.event_name == 'pull_request'",
        "failure() && steps.docs.outcome == 'failure'",
    )
    for step in jobs["test"]["steps"][1:]:
        if step.get("if") not in skipped:
            _fail(f"CI/CD test must skip the rest for a known tree: {step}")
    run = _step(jobs["test-shard"], "Test")["run"]
    if "--shard=${{ matrix.shard }}/${{ strategy.job-total }}" not in run or "--dataflow=dump" not in run:
        _fail("CI/CD test-shard must run its own share and dump the dataflow")


def test_cicd_checks_generated_docs_on_pull_requests_only_and_hands_over_the_patch() -> None:
    test = _jobs()["test"]
    docs = _step(test, "Docs")
    if docs.get("if") != "github.event_name == 'pull_request'":
        _fail("CI/CD must check generated docs on pull requests and never block a deploy on them")
    if 'tools.ci.gendocs "$RUNNER_TEMP/docs.patch"' not in docs["run"]:
        _fail("CI/CD test must rebuild the generated docs")
    upload = _step(test, "Upload docs patch")
    if upload.get("if") != "failure() && steps.docs.outcome == 'failure'" or docs.get("id") != "docs":
        _fail("CI/CD test must upload the patch when the docs check fails")
    if upload["with"]["name"] != "docs-patch" or upload["with"]["path"] != "${{ runner.temp }}/docs.patch":
        _fail("CI/CD test must upload docs.patch as docs-patch")


def test_cicd_deploys_the_commit_it_tested() -> None:
    deploy = _jobs()["deploy"]
    if deploy["env"].get("DEPLOY_SHA") != "${{ github.sha }}":
        _fail("CI/CD deploy must pin DEPLOY_SHA to the commit of this run")
    run = _step(deploy, "SSH deploy")["run"]
    if '"DEPLOY_SHA",' not in run:
        _fail("CI/CD deploy must export DEPLOY_SHA to deploy/update.sh")


def test_cicd_wiki_name_differs() -> None:
    data = yaml.safe_load(CICD.read_text(encoding="utf-8"))
    wiki = yaml.safe_load(WIKI.read_text(encoding="utf-8"))
    if wiki["name"] == data["name"]:
        _fail("wiki workflow name must differ from CI/CD")
