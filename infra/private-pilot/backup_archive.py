"""Seal or open a completed release backup using an operator RSA certificate and OpenSSL 3."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


DATA = ("catalog-v1.sqlite", "provider-ledger.sqlite", "release-state.json", "research-summary.json")
MANIFEST = "backup-sha256.json"
FILES = (*DATA, MANIFEST)


def verify(directory):
    for name in FILES:
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing regular backup file {name}")
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    if set(manifest) != set(DATA):
        raise ValueError("Unexpected backup manifest")
    for name in DATA:
        with (directory / name).open("rb") as source:
            if hashlib.file_digest(source, "sha256").hexdigest() != manifest[name]:
                raise ValueError(f"Backup digest mismatch for {name}")


def seal(source, target, recipient, openssl):
    verify(source)
    with tempfile.TemporaryFile(dir=source.parent) as packed:
        with tarfile.open(fileobj=packed, mode="w") as archive:
            for name in FILES:
                archive.add(source / name, arcname=name, recursive=False)
        packed.seek(0)
        with target.open("xb") as ciphertext:
            try:
                subprocess.run([openssl, "cms", "-encrypt", "-binary", "-outform", "DER",
                                "-aes-256-gcm", "-recip", recipient, "-keyopt", "rsa_padding_mode:oaep",
                                "-keyopt", "rsa_oaep_md:sha256"], stdin=packed, stdout=ciphertext, check=True)
            except BaseException:
                ciphertext.close()
                target.unlink()
                raise


def open_backup(source, target, recipient, key, openssl):
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as staging:
        base = Path(staging)
        with tempfile.TemporaryFile(dir=base) as packed:
            subprocess.run([openssl, "cms", "-decrypt", "-binary", "-inform", "DER",
                            "-in", source, "-recip", recipient, "-inkey", key], stdout=packed, check=True)
            packed.seek(0)
            verified = base / "verified"
            verified.mkdir(mode=0o700)
            with tarfile.open(fileobj=packed, mode="r:") as archive:
                for entry in archive:
                    if entry.name not in FILES or not entry.isreg():
                        raise ValueError("Unexpected backup archive member")
                    with (verified / entry.name).open("xb") as output, archive.extractfile(entry) as contents:
                        shutil.copyfileobj(contents, output)
            verify(verified)
            verified.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("seal", "open"):
        cmd = commands.add_parser(action)
        cmd.add_argument("source", type=Path)
        cmd.add_argument("target", type=Path)
        cmd.add_argument("recipient", type=Path)
        if action == "open":
            cmd.add_argument("key", type=Path)
        cmd.add_argument("--openssl", default="openssl")
    args = vars(parser.parse_args())
    os.umask(0o077)
    (seal if args.pop("action") == "seal" else open_backup)(**args)
