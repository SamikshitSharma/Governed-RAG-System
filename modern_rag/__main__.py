"""Run from the isolated worktree with the preserved workspace interpreter."""
import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from time import perf_counter

from config import EMBEDDING_BACKEND
from experiments.corpus import DATA, build_index, read
from modern_rag.index import CACHED, INDEX, snapshot
from modern_rag.providers import Provider, RUNTIME, live_ledger, prewarm_sdks
from modern_rag.runtime import FALLBACK_STORE, QUESTIONS, execute, index, provider_enabled


def ledger_summary():
    path = RUNTIME / "provider-ledger.sqlite"
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        has_scope = "operation" in {r[1] for r in conn.execute("PRAGMA table_info(calls)")}
        where = " WHERE operation='op07'" if has_scope else ""
        rows = conn.execute(
            "SELECT provider, model, phase, result, COUNT(*), SUM(input_tokens), SUM(output_tokens),"
            " SUM(charged), SUM(estimated) FROM calls" + where + " GROUP BY provider, model, phase, result"
        ).fetchall()
    fields = ("provider", "model", "phase", "status", "calls", "input_tokens", "output_tokens",
              "accounted_nanodollars", "reserved_nanodollars")
    return [dict(zip(fields, row, strict=True)) for row in rows]


def prepare_local():
    if EMBEDDING_BACKEND != "local":
        raise RuntimeError("Operation 07 legacy fallback must use signed-token hashing.")
    if not FALLBACK_STORE.exists():
        snapshot()
        build_index(FALLBACK_STORE, read(DATA / "corpus-v1.json"))
    elif not (FALLBACK_STORE / "synthetic-inventory.json").is_file():
        raise RuntimeError("Incomplete local fallback index. Preserve it for inspection.")


def evaluate(cases):
    results = []
    for case in cases:
        rankings = []
        start = perf_counter()
        result = execute(case["question"], "op07-development", case["role"], scope="development",
                         observe=rankings.append)
        observed = rankings[0] if rankings else {}
        primary, gold = set(observed.get("primary", [])), set(case["gold"])
        results.append(dict(
            case=case["id"], role=case["role"], question=case["question"],
            decision=result.final_decision.value, expected=case["expected"], reason=result.reason_code,
            answer=result.generated_answer.answer_text if result.generated_answer else None,
            expected_facts_present=all(f.casefold() in result.response_text.casefold() for f in case["facts"]),
            citations=result.source_traces,
            required_facts={fact: fact.casefold() in result.response_text.casefold() for fact in case["facts"]},
            approved_gold=case["gold"], hits=len(primary & gold),
            precision=[len(primary & gold), len(primary)] if gold else None,
            recall=[len(primary & gold), len(gold)] if gold else None,
            rankings=observed, duration_ms=round((perf_counter() - start) * 1000, 2),
            governance=result.pipeline_stages["release"],
        ))
    return results


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("action", choices=("local", "index", "pilot", "ledger"))
    cli.add_argument("--output", type=Path)
    cli.add_argument("--case", nargs="+")
    args = cli.parse_args()
    RUNTIME.mkdir(exist_ok=True)
    if args.action == "local":
        prepare_local()
        return
    if args.action == "ledger":
        payload = ledger_summary()
    else:
        if not provider_enabled():
            cli.error("Approved provider configuration is required.")
        if args.action == "index":
            prepare_local()
            store = index()
            if not INDEX.exists():
                store.build(CACHED, Provider(live_ledger(), "development").embed)
            if not store.ready():
                raise RuntimeError("Semantic index failed manifest verification.")
            payload = {"index": store.manifest, "ledger": ledger_summary()}
        else:
            if not index().ready():
                cli.error("Build the semantic index first.")
            cases = read(QUESTIONS)["cases"]
            chosen = [case for case in cases if not args.case or case["id"] in args.case]
            if not chosen or args.case and set(args.case) != {case["id"] for case in chosen}:
                cli.error("Unknown engineering case.")
            sdk_startup = prewarm_sdks()
            payload = {"cases": evaluate(chosen), "ledger": ledger_summary(), "sdk_startup": sdk_startup}
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(payload, out, indent=2, ensure_ascii=False)
            out.write("\n")
    else:
        print(json.dumps(payload, indent=2))


if __name__ == "__main__":
    main()
