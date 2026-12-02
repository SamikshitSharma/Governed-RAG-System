"""Local operator commands. Credential values are written exclusively to private runtime files."""
import argparse
from pathlib import Path

from enterprise.catalog import Catalog, DATABASE, RUNTIME


def main():
    cli = argparse.ArgumentParser()
    ops = cli.add_subparsers(dest="command", required=True)
    ops.add_parser("prepare")
    rotate = ops.add_parser("rotate")
    rotate.add_argument("subject")
    rotate.add_argument("role")
    rotate.add_argument("--ttl", type=int, default=28800)
    rotate.add_argument("--output", required=True, type=Path)
    revoke = ops.add_parser("revoke")
    revoke.add_argument("subject")
    args = cli.parse_args()
    catalog = Catalog()
    if args.command == "prepare":
        catalog.initialize()
    elif args.command == "rotate":
        output = args.output.resolve()
        if RUNTIME.resolve() not in output.parents or output.suffix != ".token" or output == DATABASE:
            cli.error("Write the token to a new .token file in the private Operation 08 runtime.")
        with output.open("x", encoding="ascii") as file:
            file.write(catalog.rotate(args.subject, args.role, args.ttl))
    else:
        catalog.revoke(args.subject)


if __name__ == "__main__":
    main()
