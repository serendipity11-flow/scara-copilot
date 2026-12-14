# SCARA Run Copilot on AWS

A serverless, event-driven copilot for a real robot campaign: 500 pen-drawing runs of a 2-joint SCARA
(5 shapes × 10 speeds × 10 repetitions, 100 Hz joint data). Each run that lands in S3 is processed by
Lambda: Parquet for Athena, per-run features, an anomaly check against earlier runs, a structured report
from Amazon Nova, an embedding in S3 Vectors, and an alert by e-mail and webhook (n8n). A LangChain agent
on Bedrock answers engineering questions with SQL, report search and plots.

```
scripts/replay.py ──upload──▶ S3 raw/*.parquet ──event──▶ Ingest Lambda
                                                           ├─▶ S3 samples/ (Parquet) ┐
                                                           ├─▶ S3 runs/ (JSON)       ├─ Glue tables ─▶ Athena
                                                           ├─▶ Bedrock Nova Lite: JSON run report
                                                           ├─▶ Bedrock Titan embeddings ─▶ S3 Vectors
                                                           └─▶ anomaly? ─▶ SNS e-mail + webhook (n8n)
scripts/ask.py ──SigV4──▶ Agent Lambda (function URL, LangChain + Bedrock) ─▶ tools: sql · search · plot
GitHub Actions: pytest ─▶ build (Linux wheels) ─▶ smoke test ─▶ sam deploy (OIDC role, no stored keys)
```

## Results (offline, from the same code that runs in Lambda)

**The anomaly check finds a real hardware change without being told.** In the bicycle session the pen was
reseated after run 44. The check flags run 45 (−10.7 % against the same-speed median, robust z −7.1) and 46,
and declares a level shift at run 47 with the new regime starting at run 45. After that it adapts and stays
quiet. In the other 400 runs it raises 4 single alarms (1 %).

![bicycle session](figures/bicycle_session.png)

**Tracking error falls with speed for every shape** (median and range over 10 repetitions). The slowest
speed, 0.02 m/s, is the least accurate, which suggests friction or stick-slip at low speed rather than dynamic limits.

![rms vs speed](figures/rms_vs_speed.png)

**A geometry model does not transfer to unseen shapes.** Gradient boosting on speed and path geometry
(corners per metre, turning per metre, stroke count, length), evaluated leave-one-shape-out, ranks the
runs within a held-out shape well (Spearman 0.65–0.91) but misses its overall level. Its mean MAE is
0.28 mm, against 0.18 mm for a speed-only baseline. Five shapes are too few to learn shape effects; more
shapes or physical features would be needed (`analysis/signal_model.py`, `figures/signal_model.json`).

**Agent:** score on the 10 questions with known answers, cost and latency are filled in by
`scripts/eval_agent.py` after deployment (`figures/agent_eval.json`).

## Repository

| Path | What |
| --- | --- |
| `template.yaml` | SAM: S3, 2 Lambdas, Glue tables (partition projection), Athena workgroup (1 GB scan cap), SNS, S3 Vectors |
| `src/copilot/` | shared code: run files, features, anomaly check, Bedrock report/embedding, table schemas |
| `src/ingest/app.py` | S3-triggered ingest |
| `src/agent/` | agent (LangChain `ChatBedrockConverse`, manual tool loop, ≤ 5 tool calls) and its tools |
| `scripts/prep.py` | split the session files into 500 run files |
| `scripts/offline_replay.py` | ingest logic without AWS |
| `scripts/build.py` | Lambda packages with manylinux wheels; no Docker needed |
| `scripts/replay.py`, `ask.py`, `eval_agent.py` | demo: stream runs in, ask questions, score the agent |
| `bootstrap/github-oidc.yaml` | one-time IAM role for GitHub Actions |
| `tests/` | 24 tests: anomaly rules, features, schema vs. template, SQL guard, agent loop, ingest on mocked S3/SNS |

## Setup

### 0. Once: AWS account (≈ 20 min, console only)

1. Create the account; in *Billing → Budgets*, set a budget of 10 EUR with an e-mail alert.
2. Region **eu-north-1 (Stockholm)**.
3. *Bedrock → Model access*: check that **Amazon Nova Lite, Nova Pro and Titan Text Embeddings V2** are
   available. Then test one call in the *Bedrock playground*: new accounts sometimes start with low quotas.
4. Check that **S3 Vectors** is offered in the region. If not, deploy with `EnableVectors=false`; the agent
   then works without the search tool.

### 1a. Deploy with GitHub Actions (nothing to install locally)

1. Create a GitHub repository (e.g. `scara-copilot`) and push this folder.
2. *CloudFormation → Create stack → Upload* `bootstrap/github-oidc.yaml`, with your GitHub owner and repo name.
   Copy the output `DeployRoleArn`.
   If the workflow's AWS login fails with *Not authorized to perform sts:AssumeRoleWithWebIdentity*, GitHub
   sends ids in the token subject (`repo:owner@id/repo@id:...`, shown in CloudTrail): update the stack with
   `GitHubOwnerId` and `GitHubRepoId`.
3. In the GitHub repository: *Settings → Secrets and variables → Actions*:
   - variable `AWS_ROLE_ARN` = the role ARN (required)
   - variable `ALERT_EMAIL` = your address (optional; confirm the SNS mail afterwards)
   - secret `WEBHOOK_URL` = n8n webhook URL (optional)
   - secret `DATA_REPO_TOKEN` = read token for the data repo (optional; without it the data-based tests are skipped in CI)
4. Push to `main` or run the *deploy* workflow by hand. It runs the tests, builds, smoke-tests and deploys.
   A second job then lints and builds the web app (`web/`), deploys it to the Amplify `preview` environment,
   smoke-checks it (`scripts/web_smoke.sh`), and only then deploys and checks `production`. The deploy role needs
   nothing extra for this: PowerUserAccess covers Amplify Gen 3.

### 1b. Or deploy from this PC

```powershell
winget install Amazon.AWSCLI; winget install Amazon.SAM-CLI
aws configure                      # access key of an IAM user, region eu-north-1
.venv\Scripts\python scripts\build.py
sam deploy --guided --stack-name scara-copilot --capabilities CAPABILITY_IAM
```

### 2. Run the demo (needs AWS credentials locally: `aws configure`)

```powershell
.venv\Scripts\python scripts\prep.py --src ..\SCARAB-data\data --out data\runs     # once
$B = "scara-copilot-<account-id>-eu-north-1"
.venv\Scripts\python scripts\replay.py --bucket $B --shape bicycle --interval 2    # 100 runs, ~4 min
.venv\Scripts\python scripts\ask.py "Did anything change during the bicycle session?"
.venv\Scripts\python scripts\replay.py --bucket $B --all --interval 2              # all 500 runs, ~17 min
.venv\Scripts\python scripts\eval_agent.py
```

The alert for run 45 arrives by e-mail and webhook while the replay is running. Other questions to try:
"Which shape is hardest to draw, and how does the error depend on speed? Plot it.",
"Show the joint tracking error of bicycle run 45 while drawing."

### n8n (optional)

In n8n Cloud (trial) or a local n8n behind `cloudflared tunnel --url http://localhost:5678`: a **Webhook**
node (POST) → **Slack** or **Send Email** node with the message
`{{$json.kind}}: {{$json.shape}} run {{$json.run_id}} ({{$json.deviation_pct}} %) – {{$json.report_headline}}`.
Put the production webhook URL into `WEBHOOK_URL`.

## Cost

Pay-per-use only; nothing runs while idle. Expected for the whole campaign: Lambda and S3 within the
free tier or cents, Athena < 1 cent (the data is ~0.4 GB, and each query is capped at 1 GB), Nova Lite
for 500 reports well under 1 USD, agent questions about 1 cent each. Total: under 5 USD. Every answer
reports its token usage and an estimate.

## Teardown

```powershell
aws s3 rm s3://$B --recursive
sam delete --stack-name scara-copilot
```

## Limits and next steps

- Replay of a recorded campaign, not live recording; the same path takes new runs from the lab.
- Vision: grade the last top-camera frame of each run (ink on paper) with a multimodal model, calibrated against blind hand labels.
- Fine-tuning: a small LoRA text-to-SQL model for the agent, compared with the Bedrock model on `tests/agent_eval.json`.
- Data: the campaign data lives in a separate repository; ask its owners before making it public.

## Data and license

**Data.** The campaign data comes from [SCARAB-robot/data](https://github.com/SCARAB-robot/data)
(© 2026 SCARAB-robot, MIT License): 500 pen-drawing runs recorded in the lab, exported to Parquet.
It is not included in this repository (`data/` and `lake/` are ignored). The figures in `figures/` and the
numbers in this README are derived from it.

**License.** The code in this repository is licensed under the [MIT License](LICENSE). That license covers the
code only; the campaign data keeps its own license and owners.
