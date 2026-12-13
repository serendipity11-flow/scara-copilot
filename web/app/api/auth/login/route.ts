import { authConfig, cookie, FLOW_COOKIE, pkceChallenge, randomToken, redirectUri } from "@/lib/auth";

export async function GET(): Promise<Response> {
  const c = authConfig();
  if (!c) return new Response("Sign-in is not configured.", { status: 503 });
  const state = randomToken(16);
  const verifier = randomToken(48);
  const url = new URL(`${c.domain}/oauth2/authorize`);
  url.search = new URLSearchParams({
    response_type: "code",
    client_id: c.clientId,
    redirect_uri: redirectUri(c),
    scope: "openid profile",
    state,
    code_challenge: await pkceChallenge(verifier),
    code_challenge_method: "S256",
  }).toString();
  return new Response(null, {
    status: 302,
    headers: { Location: url.toString(), "Set-Cookie": cookie(FLOW_COOKIE, `${state}.${verifier}`, 600, "/api/auth") },
  });
}
