"use client";

import { FormEvent, useEffect, useState } from "react";
import styles from "./page.module.css";

type ToolCall = { tool: string; args: Record<string, unknown>; result_preview?: string };
type AgentResult = {
  answer: string;
  plots: string[];
  tool_calls: ToolCall[];
  usage: { input_tokens: number; output_tokens: number; usd_estimate: number; seconds: number; model: string };
};
type Turn = { question: string; result?: AgentResult; error?: string };

const EXAMPLES = [
  "Did anything change during the bicycle session? Show it in a plot.",
  "Which shape is hardest to draw fast, and why?",
  "What is the highest speed for the train shape at which tracking RMS stays under 1.6 mm?",
];

// The agent writes markdown links to its plots; the plots are shown as images, so keep only the link text.
function cleanAnswer(text: string): string {
  return text.replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, "$1").trim();
}

export default function Home() {
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [turns, setTurns] = useState<Turn[]>([]);
  // undefined = still checking; null = signed out
  const [user, setUser] = useState<{ username: string } | null | undefined>(undefined);
  const [configured, setConfigured] = useState(true);

  useEffect(() => {
    fetch("/api/me")
      .then((r) => r.json())
      .then((b) => {
        setUser(b.signedIn ? { username: b.username } : null);
        setConfigured(b.signedIn || b.configured !== false);
      })
      .catch(() => setUser(null));
  }, []);

  async function ask(q: string) {
    const text = q.trim();
    if (!text || busy) return;
    setBusy(true);
    setQuestion("");
    setTurns((t) => [{ question: text }, ...t]);
    let turn: Turn;
    try {
      const r = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: text }),
      });
      const body = await r.json().catch(() => ({ error: `HTTP ${r.status}` }));
      if (r.status === 401) setUser(null);
      turn = r.ok && !body.error ? { question: text, result: body as AgentResult } : { question: text, error: body.error ?? `HTTP ${r.status}` };
    } catch {
      turn = { question: text, error: "network error" };
    }
    setTurns((t) => [turn, ...t.slice(1)]);
    setBusy(false);
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    void ask(question);
  }

  return (
    <main className={styles.main}>
      <header className={styles.header}>
        <h1>SCARA Run Copilot</h1>
        <p>
          500 pen-drawing runs of a 2-joint SCARA robot (5 shapes × 10 speeds × 10 repetitions, 100 Hz). Ask about
          tracking quality, speed and changes during the campaign. The agent answers with SQL over Athena, a search over
          the run reports, and plots.
        </p>
        {user && (
          <p className={styles.account}>
            Signed in as <strong>{user.username}</strong> · <a href="/api/auth/logout">Sign out</a>
          </p>
        )}
      </header>

      {user === undefined && <p className={styles.muted}>Checking sign-in…</p>}
      {user === null && (
        <div className={styles.signin}>
          <p>The copilot is private: every question runs real Bedrock models and AWS queries.</p>
          {configured ? (
            <a className={styles.signinButton} href="/api/auth/login">
              Sign in
            </a>
          ) : (
            <p className={styles.error}>Sign-in is not configured yet.</p>
          )}
        </div>
      )}

      {user && (
        <>
      <form className={styles.form} onSubmit={onSubmit}>
        <textarea
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void ask(question);
            }
          }}
          placeholder="Ask a question about the runs…"
          maxLength={1000}
          rows={2}
          disabled={busy}
        />
        <button type="submit" disabled={busy || !question.trim()}>
          {busy ? "Thinking…" : "Ask"}
        </button>
      </form>

      <div className={styles.examples}>
        {EXAMPLES.map((q) => (
          <button key={q} type="button" onClick={() => void ask(q)} disabled={busy}>
            {q}
          </button>
        ))}
      </div>

      <section className={styles.turns}>
        {turns.map((t, i) => (
          <article key={turns.length - i} className={styles.turn}>
            <h2>{t.question}</h2>
            {!t.result && !t.error && <p className={styles.muted}>The agent is working (usually 3–20 s)…</p>}
            {t.error && <p className={styles.error}>{t.error}</p>}
            {t.result && (
              <>
                <p className={styles.answer}>{cleanAnswer(t.result.answer)}</p>
                {t.result.plots.map((p) => (
                  // eslint-disable-next-line @next/next/no-img-element -- presigned S3 URL, valid for 1 hour
                  <img key={p} src={p} alt="plot made by the agent" className={styles.plot} />
                ))}
                <details className={styles.details}>
                  <summary>
                    {t.result.tool_calls.map((c) => c.tool).join(" → ") || "no tools"} · {t.result.usage.seconds} s · $
                    {t.result.usage.usd_estimate.toFixed(4)}
                  </summary>
                  {t.result.tool_calls.map((c, j) => (
                    <pre key={j}>
                      {c.tool}: {typeof c.args.query === "string" ? c.args.query : JSON.stringify(c.args)}
                    </pre>
                  ))}
                  <p className={styles.muted}>
                    {t.result.usage.model} · {t.result.usage.input_tokens} input / {t.result.usage.output_tokens} output
                    tokens
                  </p>
                </details>
              </>
            )}
          </article>
        ))}
      </section>
        </>
      )}

      <footer className={styles.footer}>
        Serverless on AWS: S3 → Lambda ingest → Athena · Bedrock (Nova) · S3 Vectors · Amplify
      </footer>
    </main>
  );
}
