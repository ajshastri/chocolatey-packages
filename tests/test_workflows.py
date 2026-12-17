"""Structural checks on the workflow files that actionlint cannot express."""

from __future__ import annotations

import re
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"


def jobs(path: Path) -> dict[str, str]:
    """Job id -> the job's text block (2-space-indented keys under ``jobs:``)."""
    text = path.read_text(encoding="utf-8")
    body = text.split("\njobs:\n", 1)[1]
    blocks: dict[str, str] = {}
    current = None
    for line in body.splitlines():
        m = re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line)
        if m:
            current = m.group(1)
            blocks[current] = ""
        elif current:
            blocks[current] += line + "\n"
    return blocks


def test_publish_real_push_is_gated_by_chocolatey_environment():
    blocks = jobs(WORKFLOWS / "publish.yaml")
    assert set(blocks) == {"check", "publish"}
    publish = blocks["publish"]
    assert re.search(r"^    environment: chocolatey$", publish, re.M)
    assert "chocotools publish --changed" in publish
    # Every non-dry-run publish command lives in the gated job.
    for job, block in blocks.items():
        for cmd in re.findall(r"chocotools publish[^\n]*", block):
            if "--dry-run" not in cmd:
                assert job == "publish", f"{job} runs a real publish outside the environment: {cmd}"


def test_publish_waits_for_the_ungated_check_job():
    """The reviewer approves after validate/pack/test-install have run."""
    publish = jobs(WORKFLOWS / "publish.yaml")["publish"]
    assert re.search(r"^    needs: check$", publish, re.M)
    assert "!inputs.dry_run" in publish


def test_publish_check_job_has_no_key_and_no_environment():
    check = jobs(WORKFLOWS / "publish.yaml")["check"]
    assert "CHOCO_KEY" not in check
    assert "environment:" not in check
    assert re.findall(r"chocotools publish[^\n]*", check) == [
        'chocotools publish --changed "$env:BEFORE..$env:SHA" --dry-run',
        'chocotools publish --id "$env:IDS" --dry-run',
    ]


def test_jobs_have_room_for_a_chocolatey_feed_outage():
    """chocotools waits up to http.FEED_RETRY_BUDGET (15 min) for the feed; the job timeout must cover it."""
    expected = {("publish.yaml", "check"): 90, ("publish.yaml", "publish"): 90, ("sync.yaml", "sync"): 45}
    for (name, job), minutes in expected.items():
        block = jobs(WORKFLOWS / name)[job]
        assert re.search(rf"^    timeout-minutes: {minutes}$", block, re.M), (name, job)


def steps(job: str) -> list[str]:
    """The text of each step (``      - `` items under ``    steps:``) in a job block."""
    body = job.split("\n    steps:\n", 1)[1]
    return ["      - " + block for block in re.split(r"^      - ", body, flags=re.M)[1:]]


def step_name(step: str) -> str:
    m = re.search(r"^      - name: (.+)$", step, re.M) or re.search(r"^      - uses: (\S+)", step, re.M)
    return m.group(1)


def test_sync_checkout_does_not_persist_credentials():
    """The PAT must not sit in .git/config for chocotools/uv steps (audit M-4)."""
    checkout = steps(jobs(WORKFLOWS / "sync.yaml")["sync"])[0]
    assert step_name(checkout).startswith("actions/checkout@")
    assert re.search(r"^          persist-credentials: false$", checkout, re.M)
    assert "token:" not in checkout


def test_sync_gh_pat_only_in_the_gh_and_push_steps():
    sync_steps = {step_name(s): s for s in steps(jobs(WORKFLOWS / "sync.yaml")["sync"])}
    with_pat = {name for name, s in sync_steps.items() if "secrets.GH_PAT" in s}
    assert with_pat == {"Find open sync PR", "Commit, push and open PR"}
    for name in with_pat:
        assert re.search(r"^          GH_TOKEN: \$\{\{ secrets\.GH_PAT \}\}$", sync_steps[name], re.M), name
    assert "GH_PAT" not in sync_steps["Sync"] and "GH_TOKEN" not in sync_steps["Sync"]
    # git push authenticates through gh's credential helper, set up before the first push
    push = sync_steps["Commit, push and open PR"]
    first_push = re.search(r"^ +git push ", push, re.M)
    assert first_push and re.search(r"^ +gh auth setup-git$", push[:first_push.start()], re.M)
    # every other git command is local: no fetch/pull/push/ls-remote outside the push step
    for name, s in sync_steps.items():
        if name != "Commit, push and open PR":
            assert not re.search(r"\bgit (?:-c \S+ )*(?:push|fetch|pull|ls-remote|remote)\b", s), name


def push_paths(path: Path) -> list[str]:
    """The ``on.push.paths`` list, in order (quoted ``- "..."`` items)."""
    text = path.read_text(encoding="utf-8")
    push = re.search(r"^  push:\n(.*?)(?=^  \S)", text, re.M | re.S).group(1)
    items = re.search(r"^    paths:\n((?:      - .*\n)+)", push, re.M).group(1)
    return re.findall(r'^      - "([^"]+)"$', items, re.M)


def test_publish_push_trigger_ignores_tests_and_scripts():
    """Test-only and chocotools-only merges must not start a publish run.

    tests/fixtures/pkg/*/ has nuspecs and tools/ folders, and GitHub matched ``**/tools/**`` against
    scripts/chocotools/ (PR #30). GitHub evaluates ``paths`` in order and a later ``!`` pattern
    excludes, so the negations must come after every positive pattern.
    """
    paths = push_paths(WORKFLOWS / "publish.yaml")
    assert paths == ["**/*.nuspec", "**/tools/**", "!tests/**", "!scripts/**"]
    positive = [i for i, p in enumerate(paths) if not p.startswith("!")]
    for negation in ("!tests/**", "!scripts/**"):
        assert paths.index(negation) > max(positive), negation


def test_publish_has_no_concurrency_group():
    """A shared group would cancel pending runs while one waits for approval."""
    assert "concurrency:" not in (WORKFLOWS / "publish.yaml").read_text(encoding="utf-8")


def dependabot_updates(path: Path) -> dict[str, str]:
    """package-ecosystem -> the text of its ``updates:`` entry (no YAML parser in the stdlib)."""
    text = path.read_text(encoding="utf-8")
    assert "\t" not in text
    assert re.search(r"^version: 2$", text, re.M)
    body = text.split("\nupdates:\n", 1)[1]
    entries: dict[str, str] = {}
    for block in re.split(r"^  - ", body, flags=re.M)[1:]:
        ecosystem = re.match(r'package-ecosystem: "([a-z-]+)"\n', block).group(1)
        assert ecosystem not in entries, ecosystem
        entries[ecosystem] = block
    return entries


def test_dependabot_updates_actions_and_uv_weekly_in_groups():
    updates = dependabot_updates(WORKFLOWS.parent / "dependabot.yml")
    assert set(updates) == {"github-actions", "uv"}
    for ecosystem, prefix in (("github-actions", "ci"), ("uv", "deps")):
        block = updates[ecosystem]
        assert re.search(r'^    directory: "/"$', block, re.M), ecosystem
        assert re.search(r'^      interval: "weekly"$', block, re.M), ecosystem
        assert re.search(r'^    groups:\n      [a-z-]+:\n        patterns:\n          - "\*"$', block, re.M), ecosystem
        assert re.search(rf'^    commit-message:\n      prefix: "{prefix}"$', block, re.M), ecosystem
