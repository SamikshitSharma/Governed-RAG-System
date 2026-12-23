"""Local operator CLI. Keys and tokens are never sent to the console."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from enterprise.catalog import Catalog, DATABASE, DEFAULT_RUNTIME, RUNTIME, hand_off
from enterprise.corpus import benchmark_summary, plan, publish
from enterprise.hosting import LIMITS, ledger, load_key
from modern_rag.providers import EMBED, MODELS, Provider, RUNTIME as OP07_RUNTIME, prewarm_sdks


def ledger_summary(path=OP07_RUNTIME / "provider-ledger.sqlite"):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        operation = "operation" if "operation" in {x[1] for x in db.execute("PRAGMA table_info(calls)")} else "'op07'"
        return [dict(row) for row in db.execute(f"""
            SELECT {operation} AS operation, provider, phase, result, count(*) AS attempts,
                   sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
                   sum(estimated) AS reserved_nanos, sum(charged) AS accounted_nanos
            FROM calls GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
        """)]


def preflight(plan_data):
    prior = ledger_summary()
    planned = {"openai": plan_data["embedding_batches"] + 9, "anthropic": 6}
    for provider, (attempts, cap) in LIMITS.items():
        operation = [x for x in prior if x["provider"] == provider and x["operation"] == "op08"]
        reserved = sum(x["accounted_nanos"] for x in operation)
        overall = sum(x["accounted_nanos"] for x in prior if x["provider"] == provider)
        # Limit the actual approved index estimate plus a four-case capped smoke.
        rate = MODELS[EMBED].input_rate
        bound = (plan_data["max_embedding_input_estimate"] * rate + 9 * 13_000_000
                 if provider == "openai" else 6 * 2_000_000)
        if planned[provider] + sum(x["attempts"] for x in operation) > attempts or reserved + bound > cap or overall + bound > 4_000_000_000:
            raise RuntimeError("Operation 08 reserve or request cap would be exceeded.")
    return {"prior_ledger": prior, "planned_attempts": planned, "max_capped_smoke_questions": 4,
            "limits": LIMITS, "cumulative_cutoff_nanos": 4_000_000_000,
            "conservative_total_reservation_nanos": {"openai": plan_data["max_embedding_input_estimate"] * MODELS[EMBED].input_rate + 117_000_000,
                                                     "anthropic": 12_000_000}}


def main():
    cli = argparse.ArgumentParser()
    ops = cli.add_subparsers(dest="command", required=True)
    ops.add_parser("prepare")
    rotate = ops.add_parser("rotate")
    rotate.add_argument("subject")
    rotate.add_argument("role")
    rotate.add_argument("--ttl", type=int, default=28800)
    rotate.add_argument("--output", required=True, type=Path)
    rotate.add_argument("--research", action="store_true")
    revoke = ops.add_parser("revoke")
    revoke.add_argument("subject")
    for cmd in ("plan", "publish", "ledger", "plan-public", "publish-public"):
        action = ops.add_parser(cmd)
        action.add_argument("--output", type=Path)
    args = cli.parse_args()
    catalog = Catalog()
    if args.command == "prepare":
        catalog.initialize()
        return
    if args.command in {"plan-public", "publish-public"}:
        # The authentic public corpus is published only into its own catalog directory, offline and
        # without provider transport, benchmark summaries or hosted vectors.
        from enterprise import public_corpus
        if args.command == "publish-public":
            if RUNTIME.resolve() == DEFAULT_RUNTIME.resolve():
                cli.error("Set GOVERNED_RAG_CATALOG_RUNTIME to a separate catalog directory for the public corpus.")
            catalog.initialize()
            payload = {"publication": public_corpus.publish(catalog)}
        else:
            payload = {"plan": public_corpus.plan()}
        text = json.dumps(payload, ensure_ascii=False, indent=2)
        if args.output:
            with args.output.open("x", encoding="utf-8") as file:
                file.write(text + "\n")
        else:
            print(text)
        return
    if args.command == "rotate":
        output = args.output.resolve()
        if RUNTIME.resolve() not in output.parents or output.suffix != ".token" or output == DATABASE:
            cli.error("Write the token to a new .token file in the private Operation 08 runtime.")
        Catalog.validate_issuance(args.subject, args.role, args.ttl, args.research)
        # Prepare, publish exclusively, then activate; a failed delivery changes no identity state.
        hand_off(catalog, output, lambda deliver: catalog.rotate(
            args.subject, args.role, args.ttl, research=args.research, deliver=deliver))
        return
    if args.command == "revoke":
        catalog.revoke(args.subject)
        return
    if args.command == "ledger":
        payload = {"ledger": ledger_summary()}
    else:
        _, _, planned = plan()
        budget = preflight(planned)
        payload = {"plan": planned, "benchmark": benchmark_summary(), "budget": budget}
        if args.command == "publish":
            catalog.initialize()
            transport = Provider(ledger(), "development", load_key)
            payload["sdk_startup"] = prewarm_sdks()
            payload["publication"] = publish(catalog, transport.embed)
            payload["ledger"] = ledger_summary()
    if args.output:
        with args.output.open("x", encoding="utf-8") as file:
            json.dump(payload, file, indent=2, ensure_ascii=False)
            file.write("\n")
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
