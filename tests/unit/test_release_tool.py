from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import sys


REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
RELEASE_TOOL_PATH = REPOSITORY_ROOT / "release.py"
SPEC = importlib.util.spec_from_file_location("vodloft_release_tool", RELEASE_TOOL_PATH)
assert SPEC is not None and SPEC.loader is not None
release_tool = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = release_tool
SPEC.loader.exec_module(release_tool)


def test_semantic_version_bumps():
    assert release_tool.bump_version("1.2.3", "major") == "2.0.0"
    assert release_tool.bump_version("1.2.3", "minor") == "1.3.0"
    assert release_tool.bump_version("1.2.3", "patch") == "1.2.4"


def test_distribution_names_are_normalized_for_package_tags():
    assert release_tool.normalize_distribution_name("DailyWire_API") == "dailywire-api"
    component = release_tool.Component(
        name="DailyWire_API",
        version="1.2.3",
        manifest=Path("server/example/pyproject.toml"),
        path=Path("server/example"),
    )
    assert component.tag == "dailywire-api-v1.2.3"


def test_project_version_replacement_only_changes_project_table():
    original = (
        '[tool.example]\nversion = "9.9.9"\n\n'
        '[project]\nname = "example"\nversion = "0.1.0"\n'
    )

    updated = release_tool.replace_project_version(original, "1.0.0")

    assert '[tool.example]\nversion = "9.9.9"' in updated
    assert '[project]\nname = "example"\nversion = "1.0.0"' in updated


def test_module_version_replacement_preserves_quote_style():
    assert release_tool.replace_module_version(
        "__version__ = '0.1.0'\n",
        "2.0.0",
    ) == "__version__ = '2.0.0'\n"


def test_release_container_version_tags():
    assert release_tool.container_version_tags("2.3.4") == ["2.3.4", "2.3", "2"]


def test_publish_delegates_container_tagging_to_deploy(monkeypatch):
    calls: list[tuple[str, ...]] = []

    monkeypatch.setattr(release_tool, "verify_publish_state", lambda _version: None)
    monkeypatch.setattr(release_tool, "tags_to_publish", lambda: ([], "v2.3.4"))
    monkeypatch.setattr(release_tool, "push_release_tags", lambda *_args: None)

    def fake_run(*args: str, **_kwargs):
        calls.append(args)

    monkeypatch.setattr(release_tool, "run", fake_run)

    release_tool.publish_release(argparse.Namespace(skip_container=False, yes=True, skip_tests_check=True))

    assert [call for call in calls if call[0] == "./deploy.sh"] == [
        ("./deploy.sh", "--tag-level", "main", "2.3.4", "2.3", "2")
    ]


def test_release_candidates_sort_before_their_release():
    versions = ["1.0.0", "1.0.0rc2", "0.10.1", "1.0.0rc1", "1.0.1rc1"]

    assert sorted(versions, key=release_tool.parse_app_version) == [
        "0.10.1", "1.0.0rc1", "1.0.0rc2", "1.0.0", "1.0.1rc1",
    ]
    assert release_tool.release_of("1.0.0rc2") == "1.0.0"


def test_only_vodloft_itself_has_release_candidates():
    import pytest

    for version in ("1.0.0-rc.1", "1.0.0rc0", "1.0.0rc"):
        with pytest.raises(release_tool.ReleaseError):
            release_tool.parse_app_version(version)
    with pytest.raises(release_tool.ReleaseError):
        release_tool.parse_semver("1.0.0rc1")
    assert 'version = "1.0.0rc1"' in release_tool.replace_project_version('[project]\nversion = "0.10.1"\n', "1.0.0rc1")


def test_a_release_candidate_moves_no_channel_tag(monkeypatch):
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(release_tool, "verify_publish_state", lambda _version: None)
    monkeypatch.setattr(release_tool, "tags_to_publish", lambda: ([], "v1.0.0rc1"))
    monkeypatch.setattr(release_tool, "push_release_tags", lambda *_args: None)
    monkeypatch.setattr(release_tool, "run", lambda *args, **_kwargs: calls.append(args))

    release_tool.publish_release(argparse.Namespace(skip_container=False, yes=True, skip_tests_check=True))

    assert [call for call in calls if call[0] == "./deploy.sh"] == [("./deploy.sh", "1.0.0rc1")]


def test_a_release_candidate_is_published_from_main_or_its_pre_release_branch():
    assert release_tool.publish_branch_allowed("pre-release/1.0.0", "1.0.0rc1")
    assert release_tool.publish_branch_allowed("main", "1.0.0rc1")
    assert not release_tool.publish_branch_allowed("develop", "1.0.0rc1")
    assert release_tool.publish_branch_allowed("main", "1.0.0")
    assert not release_tool.publish_branch_allowed("pre-release/1.0.0", "1.0.0")


def test_application_release_tag_is_pushed_separately(monkeypatch):
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str, **_kwargs):
        calls.append(args)

    monkeypatch.setattr(release_tool, "run", fake_run)

    release_tool.push_release_tags(
        ["backend-v0.2.0", "config-v0.1.1"],
        "v1.1.0",
    )

    assert calls == [
        (
            "git",
            "push",
            "--atomic",
            "origin",
            "backend-v0.2.0",
            "config-v0.1.1",
        ),
        ("git", "push", "origin", "v1.1.0"),
    ]


def test_a_failing_command_without_captured_output_raises_a_release_error():
    import pytest

    with pytest.raises(release_tool.ReleaseError, match="exit code 3"):
        release_tool.run(sys.executable, "-c", "raise SystemExit(3)", capture_output=False)



def test_upgrade_steps_pin_the_release_image():
    steps = release_tool.render_upgrade_steps("2.3.4")

    assert "docker pull ghcr.io/samuelvisser/vodloft:2.3.4 " in steps
    assert "docker compose pull" not in steps
    assert "$" not in steps



def test_upgrade_steps_tag_the_release_as_the_image_compose_starts():
    steps = release_tool.render_upgrade_steps("2.3.4")
    compose = (REPOSITORY_ROOT / ".docker" / "docker-compose.yml").read_text()

    assert "docker tag ghcr.io/samuelvisser/vodloft:2.3.4 ghcr.io/samuelvisser/vodloft:latest" in steps
    assert "image: ghcr.io/samuelvisser/vodloft:latest\n" in compose


def _ci_runs(monkeypatch, runs):
    import json

    monkeypatch.setattr(release_tool.shutil, "which", lambda _name: "gh")
    monkeypatch.setattr(
        release_tool, "run", lambda *_args, **_kwargs: argparse.Namespace(stdout=json.dumps(runs)),
    )


def test_publishing_waits_until_the_tests_of_the_commit_passed(monkeypatch):
    import pytest

    passed = {"status": "completed", "conclusion": "success", "url": "https://ci/1"}
    failed = {"status": "completed", "conclusion": "failure", "url": "https://ci/2"}
    running = {"status": "in_progress", "conclusion": "", "url": "https://ci/3"}

    # A run that passed is enough, also after one that failed was started again.
    _ci_runs(monkeypatch, [failed, passed])
    release_tool.verify_tests_passed("a" * 40)

    for runs, says in (([running, failed], "still running"), ([failed], "did not pass"), ([], "No run of ci.yml")):
        _ci_runs(monkeypatch, runs)
        with pytest.raises(release_tool.ReleaseError, match=says):
            release_tool.verify_tests_passed("a" * 40)

    monkeypatch.setattr(release_tool.shutil, "which", lambda _name: None)
    with pytest.raises(release_tool.ReleaseError, match="--skip-tests-check"):
        release_tool.verify_tests_passed("a" * 40)
