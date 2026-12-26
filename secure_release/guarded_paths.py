"""Fail-closed file selection for staging, Git-tree reconstruction, export, hashing and evidence packages.

Every operation takes a complete list of files. A directory, a pattern, an empty list, a repeated name or a protected
name is an error, and it is found from the name alone, before anything is opened. Nothing here ever means "everything".

    python -m secure_release.guarded_paths tree   BASE LIST            tree ID of BASE with the listed checkout files
    python -m secure_release.guarded_paths export BASE LIST TARGET     benchmark-free test tree of BASE with the listed files
    python -m secure_release.guarded_paths hash   ROOT LIST            SHA-256 of the listed files
    python -m secure_release.guarded_paths pack   ROOT LIST TARGET     ZIP of the listed files with their SHA-256 list
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent.parent
# Protected benchmark inputs, credentials and private material, compared without regard to upper or lower case.
PROTECTED_DIRECTORIES = ("enterprise/data",)
# Two published corpora and the development fixture of the hosted-budget tests, each by exact name. Any other file in
# that directory, also a future one, stays protected.
OPEN_INPUTS = {"enterprise/data/alder-circuit-v2.json", "enterprise/data/public/ukgov-functional-standards-v1.json",
               "enterprise/data/live-development-v2.json"}
PROTECTED_PARTS = re.compile(r"\.secrets|\.git|\.env(\..+)?|benchmark-v.*|confirmatory-intake.*|.*\.(token|key|pem|pfx|p12|sqlite3?|db)(-wal|-shm|-journal)?")
ALLOWED_PARTS = {".env.example", ".env.template"}


class PathRefused(ValueError):
    """The request names something that this tool must not open."""


class ProtectedPath(PathRefused):
    """The name belongs to a protected input, a credential or private state."""


def check_name(name: str) -> str:
    """Accept one plain relative file name. Decides from the text only and opens nothing."""
    if not isinstance(name, str) or not name or name != name.strip():
        raise PathRefused("Expected a plain file name.")
    if any(ord(char) < 32 or char in '\\:*?"<>|~' for char in name) or name.startswith(("/", "-")):
        raise PathRefused(f"Not a plain relative name: {name!r}.")
    parts = name.split("/")
    # Windows ignores dots and spaces at the end of a name, so "data." would open "data".
    if any(part in ("", ".", "..") or part != part.rstrip(". ") for part in parts):
        raise PathRefused(f"Not a plain relative name: {name!r}.")
    folded = "/".join(parts).casefold()
    if name not in OPEN_INPUTS and any(folded == entry or folded.startswith(entry + "/") or entry.startswith(folded + "/") for entry in PROTECTED_DIRECTORIES):
        raise ProtectedPath(f"Protected location: {name!r}.")
    if any(PROTECTED_PARTS.fullmatch(part) and part not in ALLOWED_PARTS for part in folded.split("/")):
        raise ProtectedPath(f"Protected kind of file: {name!r}.")
    return name


def check_list(names) -> list[str]:
    """Accept an explicit list: not empty, nothing repeated, every name plain and unprotected."""
    names = [check_name(name) for name in names]
    if not names:
        raise PathRefused("The file list is empty. An empty list never means every file.")
    if len({name.casefold() for name in names}) != len(names):
        raise PathRefused("The file list repeats a name.")
    return names


def read_list(path: Path) -> list[str]:
    return check_list(line for line in path.read_text(encoding="utf-8").splitlines() if line.strip())


def read_file(root: Path, name: str) -> bytes:
    """Read one checked file. Links, junctions and second names of another file are refused before it is opened."""
    check_name(name)
    current = root
    for part in name.split("/"):
        current = current / part
        info = os.lstat(current)
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise PathRefused(f"{name!r} goes through a link.")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise PathRefused(f"{name!r} is not a regular file with a single name.")
    return current.read_bytes()


def git(root: Path, *arguments: str, environment: dict | None = None, data: bytes | None = None) -> bytes:
    done = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.fsmonitor=false", *arguments], cwd=root, input=data,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={**os.environ, **(environment or {})})
    if done.returncode:
        raise RuntimeError(f"git {arguments[0]} failed: {done.stderr.decode(errors='replace').strip()[:300]}")
    return done.stdout


def base_names(root: Path, base: str) -> dict[str, tuple[str, str]]:
    """Names, modes and object IDs of a commit. Git reads tree objects for this, never a file."""
    rows = {}
    for row in git(root, "ls-tree", "-r", "-z", "--full-tree", base).decode().split("\0"):
        if row:
            (mode, kind, identity), name = row.split("\t")[0].split(), row.split("\t", 1)[1]
            if kind != "blob" or mode not in ("100644", "100755"):
                raise PathRefused(f"{name!r} is not a regular file in {base}.")
            rows[name] = (mode, identity)
    return rows


def candidate_bytes(root: Path, name: str) -> bytes:
    """The bytes Git would store: this repository keeps text with Unix line endings."""
    content = read_file(root, name)
    return content if b"\0" in content[:8000] else content.replace(b"\r\n", b"\n")


def build_tree(root: Path, base: str, names) -> str:
    """The tree of a commit with only the listed checkout files replaced or added.

    New objects go to a temporary store. The result is refused unless it differs from the base in the listed names only.
    """
    names, known = check_list(names), base_names(root, base)
    store = git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects").decode().strip()
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "objects").mkdir()
        environment = {"GIT_INDEX_FILE": str(Path(folder, "index")), "GIT_OBJECT_DIRECTORY": str(Path(folder, "objects")),
                       "GIT_ALTERNATE_OBJECT_DIRECTORIES": store}
        git(root, "read-tree", base, environment=environment)
        rows = []
        for name in names:
            identity = git(root, "hash-object", "-w", "--stdin", environment=environment, data=candidate_bytes(root, name)).decode().strip()
            rows.append(f"{known.get(name, ('100644', ''))[0]} {identity}\t{name}\0")
        git(root, "update-index", "-z", "--add", "--index-info", environment=environment, data="".join(rows).encode())
        tree = git(root, "write-tree", environment=environment).decode().strip()
        changed = git(root, "diff-tree", "-r", "-z", "--name-only", "--no-renames", base, tree, environment=environment).decode().split("\0")
    if set(changed) - {""} != set(names):
        raise PathRefused(f"The tree and the file list disagree: {sorted((set(changed) - {''}) ^ set(names))}.")
    return tree


def export_tree(root: Path, base: str, names, target: Path) -> int:
    """Write the unprotected files of a commit, with the listed checkout files over them, to a new directory."""
    names = check_list(names)
    kept, left_out = [], []
    for name in base_names(root, base):
        try:
            kept.append(check_name(name))
        except ProtectedPath:  # Any other refusal stops the export: no file may go missing silently.
            left_out.append(name)
    target.mkdir()
    # Git gets each file by its own name. Nothing is extracted unless the archive holds exactly those names.
    archive = tarfile.open(fileobj=io.BytesIO(b"".join([git(root, "archive", "--format=tar", base, "--", *(":(literal)" + name for name in kept))])))
    members = {member.name: member for member in archive if not member.isdir()}
    if set(members) != set(kept) or not all(member.isreg() for member in members.values()):
        raise PathRefused("The archive does not hold exactly the listed files.")
    files = {name: archive.extractfile(member).read() for name, member in members.items()}
    files.update({name: candidate_bytes(root, name) for name in names})
    for name, content in files.items():
        output = target / check_name(name)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(content)
    print(f"exported {len(files)} files, {len(names)} from the checkout, protected names left out: {left_out}")
    return len(files)


def hash_files(root: Path, names) -> dict[str, str]:
    return {name: hashlib.sha256(read_file(root, name)).hexdigest() for name in check_list(names)}


def pack_files(root: Path, names, target: Path) -> dict[str, str]:
    """Create a new ZIP with exactly the listed files, then read it back and compare every byte count and digest."""
    names = check_list(names)
    digests = {}
    with zipfile.ZipFile(target, "x", zipfile.ZIP_DEFLATED) as package:
        for name in names:
            content = read_file(root, name)
            digests[name] = hashlib.sha256(content).hexdigest()
            package.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), content, zipfile.ZIP_DEFLATED)
        package.writestr(zipfile.ZipInfo("SHA256SUMS.txt", (2026, 1, 1, 0, 0, 0)), "".join(f"{digests[name]}  {name}\n" for name in names))
    with zipfile.ZipFile(target) as package:
        if package.namelist() != [*names, "SHA256SUMS.txt"] or any(
                hashlib.sha256(package.read(name)).hexdigest() != digests[name] for name in names):
            raise RuntimeError("The finished package does not match its list.")
    return digests


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=("tree", "export", "hash", "pack"))
    parser.add_argument("base", help="commit for tree and export, folder for hash and pack")
    parser.add_argument("list", type=Path, help="text file with one file name per line")
    parser.add_argument("target", type=Path, nargs="?")
    args = parser.parse_args()
    if (args.target is not None) != (args.action in ("export", "pack")):
        parser.error("Only export and pack take a target.")
    names = read_list(args.list)
    if args.action == "tree":
        print(build_tree(ROOT, args.base, names))
    elif args.action == "export":
        export_tree(ROOT, args.base, names, args.target)
    elif args.action == "hash":
        for name, digest in hash_files(Path(args.base), names).items():
            print(f"{digest}  {name}")
    else:
        print(f"packed {len(pack_files(Path(args.base), names, args.target))} files")


if __name__ == "__main__":
    main()
