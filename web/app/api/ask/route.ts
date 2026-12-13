// Server-side only: forwards one question to the agent Lambda (the browser never holds AWS credentials).
// AGENT_FUNCTION_NAME and AGENT_REGION come from the custom integration `scara_agent`; the environment's
// IAM role may invoke only that function.
import { InvokeCommand, LambdaClient } from "@aws-sdk/client-lambda";

import { currentUser } from "@/lib/auth";

const MAX_QUESTION = 1000;

let client: LambdaClient | undefined;
function lambda(): LambdaClient {
  client ??= new LambdaClient({
    region: process.env.AGENT_REGION ?? "eu-north-1",
    requestHandler: { requestTimeout: 55_000 }, // the route itself may run 60 s
  });
  return client;
}

export async function POST(req: Request): Promise<Response> {
  const user = await currentUser(req); // null also when sign-in is not configured (fail closed)
  if (!user) return Response.json({ error: "please sign in" }, { status: 401 });
  const fn = process.env.AGENT_FUNCTION_NAME;
  if (!fn) return Response.json({ error: "agent is not configured" }, { status: 500 });

  let question: unknown;
  try {
    question = ((await req.json()) as { question?: unknown }).question;
  } catch {
    return Response.json({ error: "send JSON {\"question\": \"...\"}" }, { status: 400 });
  }
  if (typeof question !== "string" || !question.trim()) {
    return Response.json({ error: "question is empty" }, { status: 400 });
  }
  if (question.length > MAX_QUESTION) {
    return Response.json({ error: `question longer than ${MAX_QUESTION} characters` }, { status: 400 });
  }

  // The hosting gateway answers 504 when the first byte takes over 25 s (measured), and the agent can take
  // longer. So the status (200) and a space go out at once, a space every 5 s keeps the response alive, and the
  // JSON answer follows; leading whitespace is valid JSON. Errors from here on arrive as {"error": ...}.
  const te = new TextEncoder();
  const username = user.username;
  const q = question.trim();
  const stream = new ReadableStream<Uint8Array>({
    async start(ctrl) {
      ctrl.enqueue(te.encode(" "));
      const beat = setInterval(() => ctrl.enqueue(te.encode(" ")), 5_000);
      try {
        const result = await askAgent(fn, q, username);
        ctrl.enqueue(te.encode(JSON.stringify(result)));
      } finally {
        clearInterval(beat);
        ctrl.close();
      }
    },
  });
  return new Response(stream, {
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store" },
  });
}

async function askAgent(fn: string, question: string, username: string): Promise<unknown> {
  try {
    const out = await lambda().send(
      new InvokeCommand({
        FunctionName: fn,
        Payload: new TextEncoder().encode(JSON.stringify({ question })),
      }),
    );
    const raw = new TextDecoder().decode(out.Payload ?? new Uint8Array());
    if (out.FunctionError) {
      console.error("agent function error", out.FunctionError, raw.slice(0, 500));
      return { error: "the agent failed on this question" };
    }
    console.log(JSON.stringify({ event: "ask", user: username, chars: question.length }));
    const res = JSON.parse(raw) as { statusCode?: number; body?: string };
    const body = typeof res.body === "string" ? JSON.parse(res.body) : res;
    if ((res.statusCode ?? 200) >= 400 && !(body && typeof body === "object" && "error" in body)) {
      return { error: `agent answered HTTP ${res.statusCode}` };
    }
    return body;
  } catch (e) {
    console.error("invoke failed", e);
    return { error: "could not reach the agent" };
  }
}
