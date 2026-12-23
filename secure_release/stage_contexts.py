"""Stage an explicit release build context from the current checkout."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parent.parent
API = (
    "answer_generator.py audit_logger.py authorization.py claim_verification.py config.py decision_gate.py "
    "embeddings.py evidence_governance.py faithfulness_checker.py hosted_generation.py models.py query.py vector_store.py "
    "api/auth.py api/main.py api/research.py enterprise/api.py enterprise/catalog.py enterprise/hosting.py "
    "enterprise/entra_identity.py enterprise/entra_web.py "
    "enterprise/public_answering.py enterprise/public_corpus.py "
    "enterprise/retrieval.py enterprise/runtime.py experiments/corpus.py modern_rag/index.py modern_rag/pipeline.py "
    "modern_rag/providers.py modern_rag/runtime.py secure_release/__init__.py secure_release/server.py secure_release/state.py"
).split()
UI = "package.json package-lock.json next.config.mjs next-env.d.ts tsconfig.json postcss.config.js tailwind.config.ts".split()
UI_SUFFIXES = {".ts", ".tsx", ".css", ".svg", ".woff2", ".txt", ".webp"}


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
        for original, destination in mappings:
            source = ROOT / original
            if source.resolve() != source or not source.is_file():
                raise RuntimeError(f"Expected regular checkout file {original}.")
            content = source.read_bytes()
            output = staged / destination
            output.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, output)
            records[destination] = hashlib.sha256(content).hexdigest()
        receipts[name] = records
    (target / "context-sha256.json").write_text(json.dumps(receipts, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
