"""The staged API context must contain every project module that the staged code imports."""
import ast
from pathlib import Path
import unittest

from secure_release.stage_contexts import API, ROOT

# Imported inside functions that the release profile never reaches: hosted inference, which release mode does
# not admit, and the raw-folder startup of the retired pre-catalog profile.
DEFERRED = {"enterprise/corpus.py", "ingest.py"}


def project_file(module):
    base = ROOT / module.replace(".", "/")
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path.relative_to(ROOT).as_posix()


def imports(path):
    """Yield (imported project file, whether it is imported when the module loads) as release mode sees it."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    local_only = {child for node in ast.walk(tree) if isinstance(node, ast.If) and ast.unparse(node.test) == "not RELEASE_MODE"
                  for statement in node.body for child in ast.walk(statement)}
    inside = {child for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda))
              for child in ast.walk(node)}
    for node in ast.walk(tree):
        if node in local_only:
            continue
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise AssertionError(f"{path} uses a relative import; extend this check.")
            names = [node.module] + [f"{node.module}.{alias.name}" for alias in node.names]
        for name in names:
            found = project_file(name)
            if found:
                yield found, node not in inside


class ReleaseStagingTests(unittest.TestCase):
    def test_every_staged_module_exists_once(self):
        self.assertEqual(len(API), len(set(API)))
        self.assertEqual([path for path in API if not (ROOT / path).is_file()], [])

    def test_imports_of_staged_modules_are_staged(self):
        missing = {(path, found) for path in API for found, _ in imports(path) if found not in API}
        at_load = {(path, found) for path in API for found, loads in imports(path) if loads and found not in API}
        self.assertEqual(at_load, set())
        self.assertEqual({found for _, found in missing} - DEFERRED, set())

    def test_no_research_or_catalog_data_is_staged(self):
        self.assertEqual([path for path in API if not path.endswith(".py") or "/data/" in path or "benchmark" in path], [])


if __name__ == "__main__":
    unittest.main()
