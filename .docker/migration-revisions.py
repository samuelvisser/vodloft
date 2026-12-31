"""The database and background migration revisions of this checkout.

    migration-revisions.py                 prints "<database head> <background migration head>"
    migration-revisions.py --upgrades D B  says whether this checkout's migrations hold the database revision D and
                                           the background migration revision B, so installing it keeps a database
                                           at those revisions the same or upgrades it; exits 1 when not

Image builds pass the heads as build arguments, so every image carries them as labels and the revision an image brings
a database to can be read without running it:

    docker image inspect --format '{{index .Config.Labels "vodloft.database-revision"}}' <image>

It reads the migration files as text, with the standard library only, so it runs before the image or VODLoft's own
environment exists. The image build checks the heads against VODLoft's own migration code.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "server/backend/src/backend/db"
FOLDERS = {"database": DB / "alembic/versions", "background migration": DB / "background_migrations/versions"}


def assigned(path: Path, name: str) -> object:
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        if any(isinstance(target, ast.Name) and target.id == name for target in targets):
            return ast.literal_eval(node.value)
    return None


def history(folder: Path) -> tuple[set[str], str]:
    """Every revision in the folder, and its one head."""
    revisions: set[str] = set()
    parents: set[str] = set()
    for path in folder.glob("*.py"):
        revision = assigned(path, "revision")
        if not isinstance(revision, str):
            continue
        revisions.add(revision)
        down = assigned(path, "down_revision")
        parents.update([down] if isinstance(down, str) else down or ())
    heads = sorted(revisions - parents)
    if len(heads) != 1:
        sys.exit(f"{folder.name} in {folder.parent.name} has {len(heads)} heads: {', '.join(heads) or 'none'}")
    return revisions, heads[0]


def main(args: list[str]) -> int:
    histories = {kind: history(folder) for kind, folder in FOLDERS.items()}
    if not args:
        print(*(head for _revisions, head in histories.values()))
        return 0
    if args[0] != "--upgrades" or len(args) != 3:
        sys.exit(__doc__)
    ok = True
    for (kind, (revisions, head)), current in zip(histories.items(), args[1:]):
        if current == head:
            print(f"The {kind} revision stays {head}.")
        elif current in revisions:
            print(f"The {kind} revision goes from {current} to {head}: an upgrade.")
        else:
            print(f"The {kind} revision is {current}, which this version does not have: a downgrade.")
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
