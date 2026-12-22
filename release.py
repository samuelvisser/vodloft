#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tomllib
from string import Template
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent
UPGRADE_STEPS_TEMPLATE = ROOT / ".github" / "release-notes" / "upgrade-steps.md"
CI_WORKFLOW = "ci.yml"
"""The workflow whose run of a commit must have passed before that commit is published."""
SEMVER_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
# VODLoft itself can also have release candidates, such as 1.0.0rc1 (PEP 440's spelling, which Python packaging
# keeps as it is). Workspace packages only ever have MAJOR.MINOR.PATCH.
APP_VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:rc([1-9]\d*))?$")
VERSION_LINE_PATTERN = re.compile(r'^(?P<prefix>\s*version\s*=\s*")[^"]+(?P<suffix>".*)$')
MODULE_VERSION_PATTERN = re.compile(
    r'^(?P<prefix>\s*__version__\s*=\s*["\'])[^"\']+(?P<suffix>["\'].*)$'
)


class ReleaseError(RuntimeError):
    pass


@dataclass(frozen=True)
class Component:
    name: str
    version: str
    manifest: Path
    path: Path

    @property
    def tag_prefix(self) -> str:
        return normalize_distribution_name(self.name)

    @property
    def tag(self) -> str:
        return f"{self.tag_prefix}-v{self.version}"


def run(
    *args: str,
    check: bool = True,
    capture_output: bool = True,
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        args,
        cwd=ROOT,
        text=True,
        capture_output=capture_output,
    )
    if check and result.returncode != 0:
        # Without capture_output the command's own output already went to the terminal.
        detail = (result.stderr or "").strip() or (result.stdout or "").strip() or f"exit code {result.returncode}"
        raise ReleaseError(f"Command failed ({' '.join(args)}): {detail}")
    return result


def git(*args: str, check: bool = True) -> str:
    return run("git", *args, check=check).stdout.strip()


def normalize_distribution_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_semver(version: str) -> tuple[int, int, int]:
    match = SEMVER_PATTERN.fullmatch(version)
    if match is None:
        raise ReleaseError(
            f"Version '{version}' is not supported. Use semantic versioning as MAJOR.MINOR.PATCH."
        )
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def parse_app_version(version: str) -> tuple[int, int, int, int, int]:
    """VODLoft's version as a sort key, in which a release candidate comes before its release."""
    match = APP_VERSION_PATTERN.fullmatch(version)
    if match is None:
        raise ReleaseError(
            f"Version '{version}' is not supported. Use MAJOR.MINOR.PATCH, or MAJOR.MINOR.PATCHrcN for a "
            "release candidate."
        )
    major, minor, patch, candidate = match.groups()
    if candidate is None:
        return int(major), int(minor), int(patch), 1, 0
    return int(major), int(minor), int(patch), 0, int(candidate)


def is_release_candidate(version: str) -> bool:
    return parse_app_version(version)[3] == 0


def release_of(version: str) -> str:
    """The release a version leads to: 1.0.0 for 1.0.0rc2."""
    major, minor, patch, _final, _candidate = parse_app_version(version)
    return f"{major}.{minor}.{patch}"


def bump_version(version: str, level: str) -> str:
    major, minor, patch = parse_semver(version)
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    if level == "patch":
        return f"{major}.{minor}.{patch + 1}"
    raise ReleaseError(f"Unknown version bump '{level}'.")


def read_project(manifest: Path, *, app: bool = False) -> tuple[str, str]:
    with manifest.open("rb") as file:
        project = tomllib.load(file).get("project", {})
    name = project.get("name")
    version = project.get("version")
    if not isinstance(name, str) or not isinstance(version, str):
        raise ReleaseError(f"{manifest} must define [project].name and [project].version.")
    if app:
        parse_app_version(version)
    else:
        parse_semver(version)
    return name, version


def discover_components() -> list[Component]:
    components: list[Component] = []
    server_dir = ROOT / "server"
    for manifest in sorted(server_dir.glob("*/pyproject.toml")):
        name, version = read_project(manifest)
        components.append(
            Component(
                name=name,
                version=version,
                manifest=manifest,
                path=manifest.parent,
            )
        )
    return components


def replace_project_version(text: str, version: str) -> str:
    parse_app_version(version)
    lines = text.splitlines(keepends=True)
    in_project = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            in_project = stripped == "[project]"
            continue
        if not in_project:
            continue
        body = line.rstrip("\r\n")
        newline = line[len(body):]
        match = VERSION_LINE_PATTERN.match(body)
        if match is not None:
            lines[index] = f"{match.group('prefix')}{version}{match.group('suffix')}{newline}"
            return "".join(lines)
    raise ReleaseError("Could not find [project].version in pyproject.toml.")


def replace_module_version(text: str, version: str) -> str:
    parse_semver(version)
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        newline = line[len(body):]
        match = MODULE_VERSION_PATTERN.match(body)
        if match is not None:
            lines[index] = f"{match.group('prefix')}{version}{match.group('suffix')}{newline}"
            return "".join(lines)
    return text


def module_version_files(component: Component) -> list[Path]:
    source_dir = component.path / "src"
    if not source_dir.is_dir():
        return []
    files: list[Path] = []
    for init_file in sorted(source_dir.glob("*/__init__.py")):
        if "__version__" in init_file.read_text(encoding="utf-8"):
            files.append(init_file)
    return files


def version_tags(prefix: str) -> list[tuple[tuple[int, ...], str]]:
    """The release tags with this prefix, newest first. VODLoft's own (prefix "v") include release candidates."""
    tags = git("tag", "--list", f"{prefix}*", "--sort=-v:refname").splitlines()
    parse = parse_app_version if prefix == "v" else parse_semver
    parsed: list[tuple[tuple[int, ...], str]] = []
    for tag in tags:
        version = tag.removeprefix(prefix)
        try:
            parsed.append((parse(version), tag))
        except ReleaseError:
            continue
    parsed.sort(key=lambda item: item[0], reverse=True)
    return parsed


def latest_tag(prefix: str) -> str | None:
    tags = version_tags(prefix)
    return tags[0][1] if tags else None


def latest_tag_version(prefix: str) -> str | None:
    tag = latest_tag(prefix)
    return tag.removeprefix(prefix) if tag is not None else None


def path_changed_since(tag: str, path: Path) -> bool:
    relative_path = path.relative_to(ROOT).as_posix()
    result = run("git", "diff", "--quiet", f"{tag}..HEAD", "--", relative_path, check=False)
    if result.returncode == 0:
        return False
    if result.returncode == 1:
        return True
    raise ReleaseError(result.stderr.strip() or f"Could not compare {relative_path} with {tag}.")


def ensure_git_repository() -> None:
    repository_root = Path(git("rev-parse", "--show-toplevel")).resolve()
    if repository_root != ROOT.resolve():
        raise ReleaseError(f"release.py must live at the VODLoft repository root ({ROOT}).")


def ensure_clean_worktree() -> None:
    if git("status", "--porcelain"):
        raise ReleaseError("The working tree must be clean before preparing or publishing a release.")


def refresh_tags() -> None:
    run("git", "fetch", "origin", "--tags", "--quiet", capture_output=False)


def choose_version(label: str, current: str, *, allow_keep: bool) -> str:
    if is_release_candidate(current):
        current = release_of(current)
    choices = [
        ("major", bump_version(current, "major")),
        ("minor", bump_version(current, "minor")),
        ("patch", bump_version(current, "patch")),
    ]
    print(f"\n{label}: current version {current}")
    for index, (level, version) in enumerate(choices, start=1):
        print(f"  {index}. {level:<5} -> {version}")
    next_index = 4
    if allow_keep:
        print(f"  {next_index}. keep  -> {current}")
        next_index += 1
    print(f"  {next_index}. exact version")

    while True:
        answer = input("Choose: ").strip().lower()
        aliases = {"major": "1", "minor": "2", "patch": "3"}
        answer = aliases.get(answer, answer)
        if answer in {"1", "2", "3"}:
            return choices[int(answer) - 1][1]
        if allow_keep and answer in {"4", "keep", "k"}:
            return current
        exact_index = "5" if allow_keep else "4"
        if answer in {exact_index, "exact", "e"}:
            exact = input("Version (MAJOR.MINOR.PATCH, or MAJOR.MINOR.PATCHrcN for a release candidate): ").strip()
            try:
                parse_app_version(exact)
                return exact
            except ReleaseError as exc:
                print(exc)
                continue
        print("Choose major, minor, patch" + (", keep" if allow_keep else "") + ", or exact.")


def choose_package_bump(component: Component, baseline_tag: str) -> str:
    print(f"\n{component.name} changed since {baseline_tag}.")
    choices = ("major", "minor", "patch")
    for index, level in enumerate(choices, start=1):
        print(f"  {index}. {level:<5} -> {bump_version(component.version, level)}")
    while True:
        answer = input("Choose: ").strip().lower()
        aliases = {"major": "1", "minor": "2", "patch": "3"}
        answer = aliases.get(answer, answer)
        if answer in {"1", "2", "3"}:
            return bump_version(component.version, choices[int(answer) - 1])
        print("Choose major, minor, or patch.")


def show_status() -> None:
    refresh_tags()
    app_name, app_version = read_project(ROOT / "pyproject.toml", app=True)
    app_release_tag = latest_tag("v")
    print(f"{app_name}: {app_version} (latest tag: {app_release_tag or 'none'})")

    for component in discover_components():
        prefix = f"{component.tag_prefix}-v"
        tag = latest_tag(prefix)
        if tag is None:
            state = "no baseline tag"
        else:
            state = "changed" if path_changed_since(tag, component.path) else "unchanged"
        print(
            f"{component.name}: {component.version} "
            f"(latest tag: {tag or 'none'}, {state})"
        )


def apply_component_version(component: Component, version: str) -> list[Path]:
    changed: list[Path] = []
    manifest_text = component.manifest.read_text(encoding="utf-8")
    updated_manifest = replace_project_version(manifest_text, version)
    if updated_manifest != manifest_text:
        component.manifest.write_text(updated_manifest, encoding="utf-8")
        changed.append(component.manifest)

    for module_file in module_version_files(component):
        original = module_file.read_text(encoding="utf-8")
        updated = replace_module_version(original, version)
        if updated != original:
            module_file.write_text(updated, encoding="utf-8")
            changed.append(module_file)
    return changed


def validate_new_app_version(version: str) -> None:
    parse_app_version(version)
    previous = latest_tag_version("v")
    if previous is not None and parse_app_version(version) <= parse_app_version(previous):
        raise ReleaseError(
            f"VODLoft {version} must be newer than the latest release tag v{previous}."
        )


def validate_new_package_version(component: Component, version: str, previous_tag: str | None) -> None:
    parse_semver(version)
    if previous_tag is None:
        return
    previous = previous_tag.removeprefix(f"{component.tag_prefix}-v")
    if parse_semver(version) <= parse_semver(previous):
        raise ReleaseError(
            f"{component.name} {version} must be newer than its latest release tag {previous_tag}."
        )


def prepare_release(args: argparse.Namespace) -> None:
    ensure_clean_worktree()
    refresh_tags()
    if shutil.which("uv") is None and not args.dry_run:
        raise ReleaseError("uv is required so release preparation can refresh uv.lock safely.")

    app_manifest = ROOT / "pyproject.toml"
    app_name, current_app_version = read_project(app_manifest, app=True)
    if args.app_version:
        new_app_version = args.app_version
    elif args.app_bump:
        new_app_version = bump_version(current_app_version, args.app_bump)
    else:
        new_app_version = choose_version(app_name, current_app_version, allow_keep=False)
    validate_new_app_version(new_app_version)

    package_versions: dict[str, str] = {}
    candidate = is_release_candidate(new_app_version)
    if candidate:
        print(
            f"\n{new_app_version} is a release candidate: workspace packages keep their versions and get no tags "
            f"until {release_of(new_app_version)} itself."
        )
    for component in discover_components():
        prefix = f"{component.tag_prefix}-v"
        tag = latest_tag(prefix)
        if candidate:
            package_versions[component.name] = component.version
            continue
        if args.package_version:
            validate_new_package_version(component, args.package_version, tag)
            package_versions[component.name] = args.package_version
            continue
        if tag is None:
            print(
                f"{component.name}: no baseline tag yet; keeping {component.version} "
                f"and publishing {component.tag} with this release."
            )
            package_versions[component.name] = component.version
            continue
        if not path_changed_since(tag, component.path):
            print(f"{component.name}: unchanged since {tag}; no version bump needed.")
            package_versions[component.name] = component.version
            continue
        package_versions[component.name] = choose_package_bump(component, tag)

    print("\nRelease plan")
    print(f"  VODLoft: {current_app_version} -> {new_app_version}")
    components = {component.name: component for component in discover_components()}
    for name, version in package_versions.items():
        component = components[name]
        if version != component.version:
            print(f"  {name}: {component.version} -> {version}")
        else:
            print(f"  {name}: {component.version} (unchanged)")

    if args.dry_run:
        return

    tracked_paths = [app_manifest, ROOT / "uv.lock"]
    tracked_paths.extend(component.manifest for component in components.values())
    for component in components.values():
        tracked_paths.extend(module_version_files(component))
    originals = {path: path.read_bytes() for path in tracked_paths if path.exists()}

    try:
        app_text = app_manifest.read_text(encoding="utf-8")
        app_manifest.write_text(
            replace_project_version(app_text, new_app_version),
            encoding="utf-8",
        )
        for name, version in package_versions.items():
            component = components[name]
            if version != component.version:
                apply_component_version(component, version)
        run("uv", "lock", capture_output=False)
    except Exception:
        for path, content in originals.items():
            path.write_bytes(content)
        raise

    print("\nRelease versions prepared. Review the diff, commit, and merge it before publishing tags; publishing waits until CI passed on main.")
    run("git", "diff", "--stat", capture_output=False)


def tag_exists(tag: str) -> bool:
    return bool(git("tag", "--list", tag))


def container_version_tags(version: str) -> list[str]:
    """The image tags of a release. A release candidate only gets its own: no channel follows it."""
    if is_release_candidate(version):
        return [version]
    major, minor, _patch = parse_semver(version)
    return [version, f"{major}.{minor}", str(major)]


def publish_branch_allowed(branch: str, version: str) -> bool:
    """A release is published from main; a release candidate from main or the pre-release branch it tests."""
    if is_release_candidate(version):
        return branch == "main" or branch.startswith("pre-release/")
    return branch == "main"


def verify_publish_state(version: str) -> None:
    ensure_clean_worktree()
    branch = git("branch", "--show-current")
    if not publish_branch_allowed(branch, version):
        where = "main or a pre-release/* branch" if is_release_candidate(version) else "main"
        raise ReleaseError(f"Publish {version} only from {where}; current branch is '{branch or 'detached HEAD'}'.")
    run("git", "fetch", "origin", branch, "--tags", capture_output=False)
    if git("rev-parse", "HEAD") != git("rev-parse", f"origin/{branch}"):
        raise ReleaseError(f"Local {branch} must exactly match origin/{branch} before publishing a release.")


def verify_tests_passed(commit: str) -> None:
    """Refuse to publish a commit unless its run of the CI workflow passed. Asks GitHub through the GitHub CLI."""
    if shutil.which("gh") is None:
        raise ReleaseError(
            "Install the GitHub CLI (gh) so publishing can check that the tests passed, or pass --skip-tests-check."
        )
    runs = json.loads(run(
        "gh", "run", "list", "--workflow", CI_WORKFLOW, "--commit", commit,
        "--json", "status,conclusion,url", "--limit", "20",
    ).stdout or "[]")
    short = commit[:12]
    if any(found.get("conclusion") == "success" for found in runs):
        return
    running = next((found for found in runs if found.get("status") != "completed"), None)
    if running is not None:
        raise ReleaseError(f"The tests of {short} are still running ({running.get('url')}). Publish once they passed.")
    if runs:
        raise ReleaseError(f"The tests of {short} did not pass ({runs[0].get('url')}). Fix them before publishing.")
    raise ReleaseError(
        f"No run of {CI_WORKFLOW} tested {short}. Push it, or start the workflow on its branch, and publish once it passed."
    )


def tags_to_publish() -> tuple[list[str], str]:
    _app_name, app_version = read_project(ROOT / "pyproject.toml", app=True)
    validate_new_app_version(app_version)
    app_release_tag = f"v{app_version}"
    if tag_exists(app_release_tag):
        raise ReleaseError(f"Tag {app_release_tag} already exists.")
    # Workspace packages are tagged with the release itself, never with a release candidate.
    if is_release_candidate(app_version):
        return [], app_release_tag

    package_tags: list[str] = []
    for component in discover_components():
        prefix = f"{component.tag_prefix}-v"
        previous_tag = latest_tag(prefix)
        target_tag = component.tag
        if previous_tag is None:
            if not tag_exists(target_tag):
                package_tags.append(target_tag)
            continue
        if path_changed_since(previous_tag, component.path):
            previous_version = previous_tag.removeprefix(prefix)
            if parse_semver(component.version) <= parse_semver(previous_version):
                raise ReleaseError(
                    f"{component.name} changed since {previous_tag}, but its version is still "
                    f"{component.version}. Run release.py prepare and choose a version bump."
                )
            if tag_exists(target_tag):
                raise ReleaseError(f"Tag {target_tag} already exists.")
            package_tags.append(target_tag)

    return package_tags, app_release_tag


def deploy_command() -> list[str]:
    """Return the command that runs deploy.sh on this platform.

    Windows cannot execute a shell script directly, so run it through the bash that ships
    with Git for Windows. The bash in System32 is WSL's and runs in a different environment.
    """
    if sys.platform != "win32":
        return ["./deploy.sh"]
    candidates: list[Path] = []
    git_executable = shutil.which("git")
    if git_executable:
        git_root = Path(git_executable).resolve().parent.parent
        candidates += [git_root / "bin" / "bash.exe", git_root / "usr" / "bin" / "bash.exe"]
    bash = shutil.which("bash")
    if bash and "system32" not in bash.lower():
        candidates.append(Path(bash))
    for candidate in candidates:
        if candidate.is_file():
            return [str(candidate), "./deploy.sh"]
    raise ReleaseError(
        "deploy.sh needs bash. Install Git for Windows (it includes Git Bash) or run "
        "publish with --skip-container after deploying the image yourself."
    )


def push_release_tags(package_tags: list[str], app_release_tag: str) -> None:
    if package_tags:
        run("git", "push", "--atomic", "origin", *package_tags, capture_output=False)
    run("git", "push", "origin", app_release_tag, capture_output=False)


def publish_release(args: argparse.Namespace) -> None:
    verify_publish_state(read_project(ROOT / "pyproject.toml", app=True)[1])
    if args.skip_tests_check:
        print("Not checking that the tests of this commit passed (--skip-tests-check).")
    else:
        verify_tests_passed(git("rev-parse", "HEAD"))
    if not args.skip_container:
        deploy_command()
    package_tags, app_release_tag = tags_to_publish()
    tags = [*package_tags, app_release_tag]
    app_version = app_release_tag.removeprefix("v")
    image_tags = container_version_tags(app_version)
    # A release candidate moves none of the channel tags (latest, pre-release, develop, test).
    tag_level = [] if is_release_candidate(app_version) else ["--tag-level", "main"]

    if package_tags:
        print("Package Git tags to publish:")
        for tag in package_tags:
            print(f"  {tag}")
    else:
        print("Package Git tags to publish: none")
    print("Application Git tag to publish separately:")
    print(f"  {app_release_tag}")
    if not args.skip_container:
        print("GHCR image tags to publish:")
        for tag in [*image_tags, *(["latest"] if tag_level else [])]:
            print(f"  ghcr.io/samuelvisser/vodloft:{tag}")

    if not args.yes:
        answer = input("Publish this release? [y/N] ").strip().lower()
        if answer not in {"y", "yes"}:
            print("Release publishing cancelled.")
            return

    if not args.skip_container:
        run(
            *deploy_command(),
            *tag_level,
            *image_tags,
            capture_output=False,
        )

    created: list[str] = []
    try:
        for tag in tags:
            message = f"VODLoft {tag.removeprefix('v')}" if tag.startswith("v") else f"Release {tag}"
            run("git", "tag", "-a", tag, "-m", message, capture_output=False)
            created.append(tag)
        push_release_tags(package_tags, app_release_tag)
    except Exception:
        for tag in created:
            run("git", "tag", "-d", tag, check=False, capture_output=False)
        raise

    print(
        f"Published {len(package_tags)} package Git tag(s) and application tag {app_release_tag}. "
        "The application tag was pushed separately and will trigger the GitHub Release workflow."
    )


def render_upgrade_steps(version: str) -> str:
    """The short upgrade instructions for one release, pinned to its exact image tag."""
    parse_app_version(version)
    return Template(UPGRADE_STEPS_TEMPLATE.read_text(encoding="utf-8")).substitute(version=version)


def print_upgrade_steps(args: argparse.Namespace) -> None:
    version = args.version or read_project(ROOT / "pyproject.toml", app=True)[1]
    print(render_upgrade_steps(version), end="")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare and publish VODLoft application and workspace package releases."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("status", help="Show application/package versions and changed-package state.")

    prepare = subparsers.add_parser("prepare", help="Prompt for release versions and update manifests.")
    prepare.add_argument(
        "--app-version",
        help="Set an exact VODLoft MAJOR.MINOR.PATCH version, or MAJOR.MINOR.PATCHrcN for a release candidate.",
    )
    prepare.add_argument("--app-bump", choices=("major", "minor", "patch"))
    prepare.add_argument(
        "--package-version",
        help="Set every workspace package to this exact MAJOR.MINOR.PATCH version instead of prompting per package.",
    )
    prepare.add_argument("--dry-run", action="store_true", help="Show the release plan without writing files.")

    publish = subparsers.add_parser(
        "publish",
        help="Publish the GHCR image, create package/app tags, and push them from main.",
    )
    publish.add_argument(
        "--skip-container",
        action="store_true",
        help="Do not run deploy.sh to build/push the GHCR image.",
    )
    publish.add_argument("--yes", action="store_true", help="Skip the final publish confirmation.")
    publish.add_argument(
        "--skip-tests-check",
        action="store_true",
        help=f"Publish without checking that the {CI_WORKFLOW} run of this commit passed.",
    )

    upgrade_steps = subparsers.add_parser(
        "upgrade-steps",
        help="Print the upgrade instructions for a release's notes, pinned to its image tag.",
    )
    upgrade_steps.add_argument("--version", help="The release (default: the version in pyproject.toml).")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        ensure_git_repository()
        if args.command == "status":
            show_status()
        elif args.command == "prepare":
            prepare_release(args)
        elif args.command == "publish":
            publish_release(args)
        elif args.command == "upgrade-steps":
            print_upgrade_steps(args)
        else:
            parser.error(f"Unknown command {args.command}")
    except (ReleaseError, OSError, tomllib.TOMLDecodeError) as exc:
        print(f"release: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
