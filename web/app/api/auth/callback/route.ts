import {
  authConfig,
  cookie,
  cookieValue,
  FLOW_COOKIE,
  redirectUri,
  SESSION_COOKIE,
  verifyIdToken,
} from "@/lib/auth";

function fail(msg: string, status = 400): Response {
  return new Response(`Sign-in failed: ${msg}`, {
    status,
    headers: { "Set-Cookie": cookie(FLOW_COOKIE, "", 0, "/api/auth") },
  });
}

export async function GET(req: Request): Promise<Response> {
  const c = authConfig();
  if (!c) return fail("not configured", 503);
  const params = new URL(req.url).searchParams;
  const code = params.get("code");
  const [state, verifier] = (cookieValue(req, FLOW_COOKIE) ?? "").split(".");
  if (!code || !state || !verifier || params.get("state") !== state) return fail("invalid or expired sign-in request");

  const r = await fetch(`${c.domain}/oauth2/token`, {
    method: "POST",
    headers: {
      "Content-Type": "application/x-www-form-urlencoded",
      Authorization: "Basic " + Buffer.from(`${c.clientId}:${c.clientSecret}`).toString("base64"),
    },
    body: new URLSearchParams({
      grant_type: "authorization_code",
      code,
      redirect_uri: redirectUri(c),
      code_verifier: verifier,
    }),
  });
  if (!r.ok) {
    console.error("token exchange failed", r.status, (await r.text()).slice(0, 300));
    return fail("token exchange failed", 502);
  }
  const { id_token } = (await r.json()) as { id_token?: string };
  if (!id_token) return fail("no id token", 502);

  let exp: number;
  try {
    exp = Number((await verifyIdToken(id_token, c)).exp);
  } catch {
    return fail("invalid id token", 401);
  }
  const headers = new Headers({ Location: `${c.appUrl}/` });
  headers.append("Set-Cookie", cookie(SESSION_COOKIE, id_token, exp - Date.now() / 1000));
  headers.append("Set-Cookie", cookie(FLOW_COOKIE, "", 0, "/api/auth"));
  return new Response(null, { status: 302, headers });
}
