"""Create short-lived synthetic credentials without printing their values."""
from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import time
from pathlib import Path

DEMO_ROLES = ("public", "employee", "manager", "auditor", "engineering", "executive", "admin")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New private directory outside the Git checkout")
    parser.add_argument("--hours", type=int, default=24, choices=range(1, 49), metavar="1-48")
    args = parser.parse_args()
    directory = args.directory.resolve()
    if not directory.parent.is_dir() or (Path(__file__).resolve().parents[1] in directory.parents):
        parser.error("Choose a new directory inside an existing private workspace outside the checkout.")
    directory.mkdir(exist_ok=False)
    expires_at = int(time.time()) + args.hours * 3600
    registry = []
    for role in DEMO_ROLES:
        subject = f"demo-{role}"
        token = secrets.token_urlsafe(32)
        (directory / f"{subject}.token").write_text(token, encoding="ascii")
        registry.append({
            "subject": subject,
            "role": role,
            "sha256": hashlib.sha256(token.encode("ascii")).hexdigest(),
            "expires_at": expires_at,
        })
    (directory / "identities.json").write_text(json.dumps(registry, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
