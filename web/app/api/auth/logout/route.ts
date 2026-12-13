import { authConfig, cookie, SESSION_COOKIE } from "@/lib/auth";

export async function GET(): Promise<Response> {
  const c = authConfig();
  // Also end the Cognito session, so the next sign-in asks for the password again.
  const location = c
    ? `${c.domain}/logout?${new URLSearchParams({ client_id: c.clientId, logout_uri: `${c.appUrl}/` })}`
    : "/";
  return new Response(null, {
    status: 302,
    headers: { Location: location, "Set-Cookie": cookie(SESSION_COOKIE, "", 0) },
  });
}
