"""Score the deployed agent on tests/agent_eval.json (questions with known answers).

    python scripts/eval_agent.py [--url ...] [--out figures/agent_eval.json]

A question passes if the answer contains every expected word and, for every expected number, some number
in the answer within 1 % (or 0.006 absolute). The answers were computed from the offline replay.
"""
from __future__ import annotations

import argparse
import json
import os
import re

import boto3

from ask import ask, stack_output

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def passes(answer: str, case: dict) -> bool:
    nums = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", answer.replace(",", ""))]
    ok_words = all(w.lower() in answer.lower() for w in case.get("contains", []))
    ok_nums = all(any(abs(n - e) <= max(0.01 * abs(e), 0.006) for n in nums) for e in case.get("numbers", []))
    return ok_words and ok_nums


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url")
    ap.add_argument("--stack", default="scara-copilot")
    ap.add_argument("--region", default=None)
    ap.add_argument("--out", default=os.path.join(ROOT, "figures", "agent_eval.json"))
    ap.add_argument("--local", action="store_true", help="run the agent here on the local lake")
    ap.add_argument("--lake", default=None)
    a = ap.parse_args()
    if a.local:
        from local_agent import local_answer
        call = lambda q: local_answer(q, a.lake, region=a.region)  # noqa: E731
    else:
        region = a.region or boto3.Session().region_name or "eu-north-1"
        url = a.url or stack_output(a.stack, "AgentUrl", region)
        call = lambda q: ask(url, q, region)  # noqa: E731
    cases = json.load(open(os.path.join(ROOT, "tests", "agent_eval.json")))
    results, usd, secs = [], 0.0, 0.0
    for c in cases:
        try:
            r = call(c["q"])
            ok = passes(r["answer"], c)
            usd += r["usage"]["usd_estimate"]
            secs += r["usage"]["seconds"]
            results.append({**c, "pass": ok, "answer": r["answer"], "tools": [t["tool"] for t in r["tool_calls"]],
                            "usage": r["usage"]})
        except Exception as e:
            ok = False
            results.append({**c, "pass": False, "error": str(e)})
        print(f"{'PASS' if ok else 'FAIL'}  {c['q']}")
    n_ok = sum(r["pass"] for r in results)
    summary = {"passed": n_ok, "total": len(cases), "usd_total": round(usd, 4),
               "usd_per_question": round(usd / len(cases), 5), "seconds_per_question": round(secs / len(cases), 1),
               "results": results}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    json.dump(summary, open(a.out, "w"), indent=1)
    print(f"\n{n_ok}/{len(cases)} passed, about {summary['usd_per_question']} USD and "
          f"{summary['seconds_per_question']} s per question -> {a.out}")


if __name__ == "__main__":
    main()
