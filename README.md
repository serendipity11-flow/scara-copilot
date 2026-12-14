# SCARA Run Copilot on AWS

**An AI assistant for robot test data.** A SCARA robot (a 2-joint arm) drew 5 shapes with a pen, at 10 speeds,
10 times each: 500 runs, logged at 100 Hz. This project processes each run as it arrives, notices when
something about the robot changes, and lets an engineer ask questions about the whole campaign in plain
language, for example *"Did anything change during the bicycle session?"*.

Everything runs serverless on AWS, costs nothing while idle, and deploys from GitHub on every push.

**Live site:** <https://scara-web.amplify.app> (sign-in required; accounts are created by the administrator)

| | Result |
|---|---|
| **Anomaly check** | Found a real hardware change (the pen was reseated) without being told; 1 % false alarms on the other 400 runs |
| **Question answering** | 10 of 10 test questions with known answers correct; about 0.3 cents and 3 s per question |
| **Cost** | Under 5 USD for the whole 500-run campaign |
| **Quality** | 25 automated tests; CI runs tests, builds and smoke checks before every deploy |

## How it works

```mermaid
flowchart LR
    A[Robot run file] -->|upload| B[(S3)]
    B -->|event| C[Ingest Lambda]
    C --> D[Features and anomaly check]
    C --> E[Run report<br/>Amazon Nova Lite]
    C --> F[Embedding<br/>Titan → S3 Vectors]
    C --> G[(Parquet tables<br/>Athena)]
    D -->|anomaly| H[Alert<br/>SNS e-mail / webhook]
    U[Engineer] --> W[Web app<br/>Amplify + Cognito sign-in]
    W --> K[Agent Lambda<br/>LangChain + Nova Pro]
    K -->|SQL| G
    K -->|search| F
    K -->|plot| P[Chart]
```

1. **A run arrives.** Uploading a run file to S3 starts the ingest function.
2. **It is measured.** The function computes how far the pen strayed from the planned path (the tracking
   error) and stores the run as Parquet, so it can be queried with SQL in Athena.
3. **It is checked.** The run is compared with earlier runs *at the same speed*, because the error depends
   strongly on speed. A run far from their median is flagged. If several runs in a row are off, the check
   declares a lasting change (a "level shift"), marks where it started, and adapts to the new normal.
4. **It is described.** An LLM (Amazon Nova Lite) writes a short structured report of the run. The report is
   stored as an embedding, so later questions can find similar runs by meaning.
5. **Someone is told.** Anomalies go out by e-mail and webhook (for example to Slack via n8n).
6. **Questions get answered.** The agent (LangChain on Amazon Bedrock) decides which tools to use: it writes
   SQL against the run tables, searches the reports, or draws a plot. It answers in plain language and
   reports what it cost.

## Results

### The anomaly check finds a real hardware change on its own

In the bicycle session the pen was reseated after run 44, which nobody told the system. The check flags run
45 (10.7 % below the median of earlier runs at the same speed; robust z-score −7.1) and run 46, then declares a
level shift at run 47 and dates its start back to run 45. After that it treats the new level as normal and
stays quiet. Across the other 400 runs it raises only 4 single alarms (1 %).

![Bicycle session: tracking error per run, with the change after run 44](figures/bicycle_session.png)

### Faster is more accurate

For every shape, the tracking error *falls* as speed rises (median and range over 10 repetitions). The
slowest speed, 0.02 m/s, is the least accurate. That points to friction or stick-slip at low speed, not to
the robot's dynamic limits.

![Tracking error against speed for each shape](figures/rms_vs_speed.png)

### Path geometry alone does not predict a new shape

A gradient-boosting model on speed and path geometry (corners and turning per metre, stroke count, length)
was tested on shapes it had never seen (leave-one-shape-out). It ranks the runs *within* a new shape well
(Spearman 0.65–0.91) but gets the shape's overall error level wrong: mean absolute error 0.28 mm, worse than
0.18 mm for a baseline that uses speed only. Five shapes are too few to learn shape effects; more shapes or
physical features would be needed. Details: `analysis/signal_model.py`, `figures/signal_model.json`.

### The agent answers correctly

On 10 questions with known answers (`tests/agent_eval.json`), such as *"Which shape has the highest mean
tracking RMS, and what is it?"* or *"How many runs were flagged by the anomaly check?"*, the deployed agent
scored **10/10**, at about **0.003 USD and 3.2 s per question** (`figures/agent_eval.json`). Questions
that need several queries and a plot take 10–25 s and about 1 cent.

## Try it

- **Web app:** <https://scara-web.amplify.app>, a Next.js page on AWS Amplify where signed-in users ask questions and see answers, plots and
  the SQL behind them. Accounts are created by the administrator (Amazon Cognito); without a valid session
  the app refuses questions. Code: `web/`.
- **Command line:** `scripts/ask.py "your question"` calls the deployed agent with your AWS credentials.
- **Without deploying anything:** local mode runs the same pipeline on your PC (see [Setup](#setup)).

## Repository

| Path | What it is |
| --- | --- |
| `src/copilot/` | Shared logic: reading run files, features, anomaly check, LLM report and embedding, table schemas |
| `src/ingest/app.py` | The ingest function, started by each upload to S3 |
| `src/agent/` | The agent (LangChain `ChatBedrockConverse`, at most 5 tool calls) and its tools: SQL with a guard, search, plot |
| `web/` | Web app (Next.js on Amplify): Cognito sign-in (OAuth with PKCE), server-side call to the agent |
| `template.yaml` | Infrastructure (AWS SAM): S3, both Lambdas, Glue tables, Athena workgroup with a 1 GB scan cap, SNS, S3 Vectors |
| `scripts/prep.py` | Splits the recorded sessions into 500 run files |
| `scripts/replay.py` | Uploads the runs to S3 one by one, as if they were being recorded |
| `scripts/ask.py`, `scripts/eval_agent.py` | Ask the agent a question; score it on the 10 test questions |
| `scripts/local_ingest.py`, `scripts/local_agent.py` | Local mode: the same pipeline on local files (only the LLM calls go to AWS) |
| `scripts/build.py`, `scripts/smoke_packages.py` | Build the Lambda packages (Linux wheels, no Docker) and smoke-test them |
| `scripts/web_smoke.sh` | Checks a deployed web environment: page loads, sign-in configured, questions refused without a session |
| `analysis/signal_model.py` | The geometry model experiment |
| `bootstrap/github-oidc.yaml` | One-time IAM role that lets GitHub Actions deploy without stored keys |
| `.github/workflows/` | `deploy.yml` (push to `main`) and `ci.yml` (other branches and pull requests) |
| `tests/` | Anomaly rules, features, schema against the template, SQL guard, agent loop, ingest on mocked S3/SNS, no secrets in the repo |

## Setup

The stack runs in **eu-north-1 (Stockholm)**; set your AWS region to match. The campaign data is in a
separate repository (see [Data and license](#data-and-license)).

### 0. AWS account (once, about 20 minutes in the console)

1. In *Billing → Budgets*, set a budget (for example 10 EUR) with an e-mail alert.
2. In *Amazon Bedrock → Model access*, check that **Amazon Nova Lite, Nova Pro and Titan Text Embeddings
   V2** are available, and try one call in the *Bedrock playground*: new accounts sometimes start with low quotas.
3. Check that **S3 Vectors** is offered in the region. If not, deploy with `EnableVectors=false`; the agent
   then works without its search tool.

### 1a. Deploy with GitHub Actions (recommended; nothing to install)

1. Fork or push this repository to GitHub.
2. In *CloudFormation → Create stack → Upload*, use `bootstrap/github-oidc.yaml` with your GitHub owner and
   repository name. Copy the output `DeployRoleArn`.
   If the workflow's AWS sign-in later fails with *Not authorized to perform sts:AssumeRoleWithWebIdentity*,
   GitHub is sending numeric ids in the token (`repo:owner@id/repo@id:...`, visible in CloudTrail): update
   the stack with `GitHubOwnerId` and `GitHubRepoId`.
3. In the repository, under *Settings → Secrets and variables → Actions*, add:
   - variable `AWS_ROLE_ARN` = the role ARN (required)
   - variable `ALERT_EMAIL` = an address for alerts (optional; confirm the SNS e-mail afterwards)
   - secret `WEBHOOK_URL` = a webhook for alerts, for example n8n (optional)
   - secret `DATA_REPO_TOKEN` = read access to the data repository (optional; without it, CI skips the data-based tests)
4. Push to `main`, or start the *deploy* workflow by hand. It runs:
   tests → Lambda build and smoke test → backend deploy (SAM) → web app lint and build →
   deploy to the Amplify `preview` environment and check it → deploy to `production` and check it.

The web app needs a one-time setup that the workflow does not do: an Amplify Gen 3 app named `scara-web`
(`web/amplify.jsonc`), a Cognito user pool with an app client, and per environment the variables
`APP_URL`, `COGNITO_DOMAIN`, `COGNITO_ISSUER`, `COGNITO_CLIENT_ID` and the secret `COGNITO_CLIENT_SECRET`,
plus the integration that passes the agent's function name. Each environment's IAM role may invoke only the
agent function.

### 1b. Or deploy from your PC

```powershell
winget install Amazon.AWSCLI; winget install Amazon.SAM-CLI
aws configure                      # an IAM user's access key, region eu-north-1
.venv\Scripts\python scripts\build.py
sam deploy --guided --stack-name scara-copilot --capabilities CAPABILITY_IAM
```

### 1c. Or run locally (no deployment)

Only the LLM calls (Bedrock) go to AWS; S3, Athena and S3 Vectors are replaced by local files and DuckDB.

```powershell
.venv\Scripts\python scripts\prep.py --src ..\SCARAB-data\data --out data\runs     # once
.venv\Scripts\python scripts\local_ingest.py                                       # writes lake/; --no-llm skips Bedrock
.venv\Scripts\python scripts\ask.py --local "Did anything change during the bicycle session?"
.venv\Scripts\python scripts\eval_agent.py --local
```

### 2. Run the demo on AWS

```powershell
.venv\Scripts\python scripts\prep.py --src ..\SCARAB-data\data --out data\runs     # once
$B = "scara-copilot-<account-id>-eu-north-1"
.venv\Scripts\python scripts\replay.py --bucket $B --shape bicycle --interval 2    # 100 runs, about 4 min
.venv\Scripts\python scripts\ask.py "Did anything change during the bicycle session?"
.venv\Scripts\python scripts\replay.py --bucket $B --all --interval 2              # all 500 runs, about 17 min
.venv\Scripts\python scripts\eval_agent.py
```

While the bicycle replay runs, the alert for run 45 arrives by e-mail and webhook. More questions to try:
*"Which shape is hardest to draw, and how does the error depend on speed? Plot it."*,
*"Show the joint tracking error of bicycle run 45 while drawing."*

**Alerts to Slack or e-mail with n8n (optional).** In n8n Cloud, or a local n8n behind
`cloudflared tunnel --url http://localhost:5678`, connect a **Webhook** node (POST) to a **Slack** or
**Send Email** node with the message
`{{$json.kind}}: {{$json.shape}} run {{$json.run_id}} ({{$json.deviation_pct}} %) – {{$json.report_headline}}`,
and put the webhook's production URL into `WEBHOOK_URL`.

## Cost

Pay-per-use only; nothing runs while idle. For the whole campaign: Lambda and S3 stay within the free tier or
cost cents; Athena less than 1 cent (about 0.4 GB of data, each query capped at 1 GB); 500 Nova Lite reports
well under 1 USD; questions about 0.3–1 cent each. Total: under 5 USD. Every answer reports its own token
usage and cost.

## Teardown

```powershell
aws s3 rm s3://$B --recursive
sam delete --stack-name scara-copilot
```

Delete the Amplify app `scara-web`, the Cognito user pool and the `bootstrap/github-oidc.yaml` stack
separately if you created them.

## Limits and next steps

- The runs are replayed from a recorded campaign; new runs from the lab would take the same path.
- **Vision:** grade the last top-camera frame of each run (the ink on paper) with a multimodal model,
  calibrated against blind hand labels.
- **Fine-tuning:** train a small LoRA text-to-SQL model for the agent and compare it with the Bedrock model on
  `tests/agent_eval.json`.

## Data and license

**Data.** The campaign data comes from [SCARAB-robot/data](https://github.com/SCARAB-robot/data)
(© 2026 SCARAB-robot, MIT License): 500 pen-drawing runs recorded in the lab, exported to Parquet.
It is not included in this repository (`data/` and `lake/` are ignored). The figures in `figures/` and the
numbers in this README are derived from it.

**License.** The code in this repository is licensed under the [MIT License](LICENSE). That license covers the
code only; the campaign data keeps its own license and owners.
