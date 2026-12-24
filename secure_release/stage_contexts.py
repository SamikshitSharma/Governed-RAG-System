"""Stage an explicit release build context from the current checkout. Every file is named, checked and read through guarded_paths."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # Also usable as a script.
from secure_release.guarded_paths import check_list, read_file  # noqa: E402

API = (
    "answer_generator.py audit_logger.py authorization.py claim_verification.py config.py decision_gate.py "
    "embeddings.py evidence_governance.py faithfulness_checker.py hosted_generation.py models.py query.py vector_store.py "
    "api/auth.py api/main.py api/research.py enterprise/api.py enterprise/catalog.py enterprise/hosting.py "
    "enterprise/entra_identity.py enterprise/entra_web.py "
    "enterprise/public_answering.py enterprise/public_corpus.py "
    "enterprise/retrieval.py enterprise/runtime.py experiments/corpus.py modern_rag/index.py modern_rag/pipeline.py "
    "modern_rag/providers.py modern_rag/runtime.py secure_release/__init__.py secure_release/server.py secure_release/state.py"
).split()
# next-env.d.ts is not staged: Next.js writes it itself in every build, and the copy in a checkout changes with the last command run there.
UI = "package.json package-lock.json next.config.mjs tsconfig.json postcss.config.js tailwind.config.ts".split()
BINARY = {".woff2", ".webp"}
UI_SUFFIXES = {".ts", ".tsx", ".css", ".svg", ".woff2", ".txt", ".webp"}


def staged_bytes(source: Path) -> bytes:
    """Return the file as Git stores it: a checkout with Windows line endings must build the same context."""
    content = read_file(source.parent, source.name)
    return content if source.suffix in BINARY else content.replace(b"\r\n", b"\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    target = args.output.resolve()
    if ROOT == target or ROOT in target.parents:
        parser.error("Stage outside the source checkout.")
    target.mkdir()
    ui_assets = subprocess.check_output(["git", "ls-files", "--", "app", "public/font-licenses"], cwd=ROOT, text=True).splitlines()
    if not ui_assets or any(Path(path).suffix not in UI_SUFFIXES for path in ui_assets):
        raise RuntimeError("Review unexpected UI assets before staging.")
    contexts = {"api": [(path, "app/" + path) for path in API] + [("secure_release/requirements.lock", "requirements.lock")],
                "ui": [(path, path) for path in UI + ui_assets],
                "edge": [("secure_release/nginx.conf", "nginx.conf")]}
    receipts = {}
    for name, mappings in contexts.items():
        mappings.append(("secure_release/Dockerfile." + name, "Dockerfile"))
        staged = target / name
        records = {}
        check_list(original for original, _ in mappings)
        for original, destination in mappings:
            source = ROOT / original
            read_file(ROOT, original)  # Refuses links anywhere on the way from the checkout root.
            content = staged_bytes(source)
            output = staged / destination
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(content)
            records[destination] = hashlib.sha256(content).hexdigest()
        receipts[name] = records
    (target / "context-sha256.json").write_text(json.dumps(receipts, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
