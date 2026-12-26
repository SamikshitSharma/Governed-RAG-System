"""Protected inputs must be refused by name, before anything is opened, in every file-selecting operation."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from secure_release import guarded_paths as guard
from secure_release.guarded_paths import PathRefused

SECRET = "enterprise/data/benchmark-v2.json"  # Only ever a stand-in inside a temporary repository here.
REFUSED = (
    SECRET, "Enterprise/Data/Benchmark-V2.JSON", "enterprise/data", "enterprise", "enterprise/data/other.json", "enterprise/data./x.json",
    "enterprise /data/x.json", "enterprise//data/x.json", "./enterprise/data/x.json", "docs/../enterprise/data/x.json", "enterprise\\data\\x.json",
    "ENTERP~1/data/x.json", "copy/benchmark-v2.json", "/etc/passwd", "D:/x.json", "docs/x.md:stream", "*", "docs/*.md", "enterprise/data/public", "enterprise/data/alder-circuit-v2.json/x", "Enterprise/data/alder-circuit-v2.json", ":(glob)**", "-rf", "", " ", ".",
    "..", ".git/config", "a/.secrets/x", ".env", ".env.local", "a/admin.token", "a/tls.key", "state/catalog-v1.sqlite", "state/catalog-v1.sqlite-wal",
    "a/confirmatory-intake-1/x.json", "a\nb", None,
)


class GuardedPathTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "repo")
        for name, content in (("a.py", b"one\n"), ("docs/b.md", b"two\n"), ("font.woff2", b"\0\r\n"), (SECRET, b"protected stand-in\n"), ("app/[id]/route.ts", b"route\n"), ("enterprise/data/alder-circuit-v2.json", b"{}\n"),
                              (".env.example", b"X=\n")):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        self.git("init", "-q")
        self.git("-c", "core.autocrlf=false", "add", "-A")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "base")
        # From here on, reading the protected file or its stored copy is impossible: both are gone.
        identity = self.git("rev-parse", "HEAD:" + SECRET).strip()
        stored = self.root / ".git/objects" / identity[:2] / identity[2:]
        os.chmod(stored, 0o600)
        stored.unlink()
        (self.root / SECRET).unlink()

    def git(self, *arguments):
        return subprocess.run(["git", *arguments], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def test_protected_and_unclear_names_are_refused_without_opening_anything(self):
        with patch.object(guard.os, "lstat", side_effect=AssertionError("touched")), patch.object(Path, "read_bytes", side_effect=AssertionError("read")), \
                patch.object(guard.subprocess, "run", side_effect=AssertionError("ran git")):
            for name in REFUSED:
                with self.subTest(name=name):
                    self.assertRaises(PathRefused, guard.check_name, name)
                    self.assertRaises(PathRefused, guard.read_file, self.root, name)
                    for action in (lambda names: guard.build_tree(self.root, "HEAD", names), lambda names: guard.hash_files(self.root, names),
                                   lambda names: guard.export_tree(self.root, "HEAD", names, self.root / "out"),
                                   lambda names: guard.pack_files(self.root, names, self.root / "out.zip")):
                        self.assertRaises(PathRefused, action, ["a.py", name])
        self.assertFalse((self.root / "out").exists() or (self.root / "out.zip").exists())

    def test_an_empty_or_repeated_list_is_an_error_and_never_means_everything(self):
        for names in ([], ["a.py", "a.py"], ["a.py", "A.py"]):
            for action in (guard.check_list, lambda names: guard.build_tree(self.root, "HEAD", names), lambda names: guard.hash_files(self.root, names)):
                self.assertRaises(PathRefused, action, names)
        empty = self.root / "list.txt"
        empty.write_text("\n \n")
        self.assertRaises(PathRefused, guard.read_list, empty)

    def test_the_tree_equals_a_real_commit_and_reads_only_the_listed_files(self):
        (self.root / "a.py").write_bytes(b"one\r\nmore\r\n")
        (self.root / "docs/b.md").write_bytes(b"changed, but not listed\n")
        (self.root / "new.py").write_bytes(b"new\n")
        read = []
        original = guard.read_file
        with patch.object(guard, "read_file", side_effect=lambda root, name: read.append(name) or original(root, name)):
            tree = guard.build_tree(self.root, "HEAD", ["a.py", "new.py"])
        self.assertEqual(read, ["a.py", "new.py"])
        self.assertNotEqual(subprocess.run(["git", "cat-file", "-e", tree], cwd=self.root, capture_output=True).returncode, 0)  # Nothing was left in the store.
        (self.root / "a.py").write_bytes(b"one\nmore\n")
        self.git("-c", "core.autocrlf=false", "add", "a.py", "new.py")
        self.assertEqual(self.git("write-tree", "--missing-ok").strip(), tree)
        self.assertEqual(self.git("rev-parse", "HEAD:" + SECRET), self.git("rev-parse", ":" + SECRET))

    def test_a_listed_file_that_is_missing_or_unchanged_is_an_error(self):
        self.assertRaises(FileNotFoundError, guard.build_tree, self.root, "HEAD", ["gone.py"])
        self.assertRaises(PathRefused, guard.build_tree, self.root, "HEAD", ["a.py"])

    def test_the_export_leaves_out_protected_names_and_survives_their_absence(self):
        (self.root / "a.py").write_bytes(b"changed\r\n")
        target = self.root.parent / "out"
        self.assertEqual(guard.export_tree(self.root, "HEAD", ["a.py"], target), 6)
        self.assertEqual(sorted(path.relative_to(target).as_posix() for path in target.rglob("*") if path.is_file()), 
                         [".env.example", "a.py", "app/[id]/route.ts", "docs/b.md", "enterprise/data/alder-circuit-v2.json", "font.woff2"])
        self.assertEqual((target / "a.py").read_bytes(), b"changed\n")
        self.assertEqual((target / "font.woff2").read_bytes(), b"\0\r\n")
        self.assertRaises(FileExistsError, guard.export_tree, self.root, "HEAD", ["a.py"], target)

    def test_the_export_stops_at_a_name_it_does_not_understand(self):
        with patch.object(guard, "base_names", return_value={"a.py": ("100644", ""), "odd~name.py": ("100644", "")}):
            self.assertRaises(PathRefused, guard.export_tree, self.root, "HEAD", ["a.py"], self.root.parent / "odd")
        self.assertFalse((self.root.parent / "odd").exists())

    def test_other_names_of_a_file_are_refused(self):
        (self.root / SECRET).write_bytes(b"protected stand-in\n")
        os.link(self.root / SECRET, self.root / "innocent.json")
        self.assertRaises(PathRefused, guard.read_file, self.root, "innocent.json")
        try:
            os.symlink(self.root / "docs", self.root / "link", target_is_directory=True)
        except OSError:  # Windows without the symbolic link right: a junction is the same kind of detour.
            subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "link"), str(self.root / "docs")], check=True, capture_output=True)
        self.assertRaises(PathRefused, guard.read_file, self.root, "link/b.md")
        self.assertRaises(PathRefused, guard.read_file, self.root, "docs")

    def test_a_package_holds_exactly_the_listed_files_and_is_never_overwritten(self):
        target = self.root / "evidence.zip"
        digests = guard.pack_files(self.root, ["a.py", "docs/b.md"], target)
        with zipfile.ZipFile(target) as package:
            self.assertEqual(package.namelist(), ["a.py", "docs/b.md", "SHA256SUMS.txt"])
        self.assertEqual(digests, {"a.py": hashlib.sha256(b"one\n").hexdigest(), "docs/b.md": hashlib.sha256(b"two\n").hexdigest()})
        self.assertRaises(FileExistsError, guard.pack_files, self.root, ["a.py"], target)


if __name__ == "__main__":
    unittest.main()
