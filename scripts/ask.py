"""Ask the agent a question through its function URL (signed with your AWS credentials).

    python scripts/ask.py "Did anything change during the bicycle session?"
    python scripts/ask.py --url https://xxxx.lambda-url.eu-north-1.on.aws/ "..."

Without --url the URL is read from the CloudFormation stack output AgentUrl.
"""
from __future__ import annotations

import argparse
import json
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest


def stack_output(stack: str, key: str, region: str | None) -> str:
    cf = boto3.client("cloudformation", region_name=region)
    outs = cf.describe_stacks(StackName=stack)["Stacks"][0]["Outputs"]
    return next(o["OutputValue"] for o in outs if o["OutputKey"] == key)


def ask(url: str, question: str, region: str) -> dict:
    session = boto3.Session(region_name=region)
    body = json.dumps({"question": question})
    req = AWSRequest(method="POST", url=url, data=body, headers={"Content-Type": "application/json"})
    SigV4Auth(session.get_credentials(), "lambda", region).add_auth(req)
    r = urllib.request.Request(url, data=body.encode(), headers=dict(req.headers), method="POST")
    with urllib.request.urlopen(r, timeout=200) as resp:
        return json.loads(resp.read())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--url")
    ap.add_argument("--stack", default="scara-copilot")
    ap.add_argument("--region", default=None)
    ap.add_argument("--json", action="store_true", help="print the full response")
    ap.add_argument("--local", action="store_true", help="run the agent here on the local lake (scripts/local_ingest.py)")
    ap.add_argument("--lake", default=None)
    a = ap.parse_args()
    if a.local:
        from local_agent import local_answer
        res = local_answer(a.question, a.lake, region=a.region)
    else:
        region = a.region or boto3.Session().region_name or "eu-north-1"
        url = a.url or stack_output(a.stack, "AgentUrl", region)
        res = ask(url, a.question, region)
    if a.json:
        print(json.dumps(res, indent=1))
        return
    print(res["answer"], "\n")
    for p in res.get("plots", []):
        print("plot:", p)
    print("tools:", ", ".join(c["tool"] for c in res["tool_calls"]) or "-")
    print("usage:", res["usage"])


if __name__ == "__main__":
    main()
