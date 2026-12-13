// Sign-in with the Cognito user pool (OAuth 2 code flow with PKCE), checked on the server.
// Config (Amplify env vars): APP_URL, COGNITO_DOMAIN, COGNITO_ISSUER, COGNITO_CLIENT_ID, COGNITO_CLIENT_SECRET (secret).
// Missing config = nobody is signed in (fail closed).
import { createRemoteJWKSet, jwtVerify, type JWTPayload } from "jose";

export const SESSION_COOKIE = "scara_session";
export const FLOW_COOKIE = "scara_oauth";

export type AuthConfig = {
  appUrl: string;
  domain: string;
  issuer: string;
  clientId: string;
  clientSecret: string;
};

export function authConfig(): AuthConfig | null {
  const c = {
    appUrl: process.env.APP_URL?.replace(/\/$/, "") ?? "",
    domain: process.env.COGNITO_DOMAIN?.replace(/\/$/, "") ?? "",
    issuer: process.env.COGNITO_ISSUER ?? "",
    clientId: process.env.COGNITO_CLIENT_ID ?? "",
    clientSecret: process.env.COGNITO_CLIENT_SECRET ?? "",
  };
  return Object.values(c).every(Boolean) ? c : null;
}

export const redirectUri = (c: AuthConfig) => `${c.appUrl}/api/auth/callback`;

let jwks: ReturnType<typeof createRemoteJWKSet> | undefined;

export async function verifyIdToken(token: string, c: AuthConfig): Promise<JWTPayload> {
  jwks ??= createRemoteJWKSet(new URL(`${c.issuer}/.well-known/jwks.json`));
  const { payload } = await jwtVerify(token, jwks, { issuer: c.issuer, audience: c.clientId });
  if (payload.token_use !== "id") throw new Error("not an id token");
  return payload;
}

export function cookieValue(req: Request, name: string): string | undefined {
  const header = req.headers.get("cookie") ?? "";
  for (const part of header.split(";")) {
    const [k, ...v] = part.trim().split("=");
    if (k === name) return decodeURIComponent(v.join("="));
  }
  return undefined;
}

/** The signed-in user of this request, or null. */
export async function currentUser(req: Request): Promise<{ username: string; exp: number } | null> {
  const c = authConfig();
  const token = cookieValue(req, SESSION_COOKIE);
  if (!c || !token) return null;
  try {
    const p = await verifyIdToken(token, c);
    return { username: String(p["cognito:username"] ?? p.sub), exp: Number(p.exp) };
  } catch {
    return null;
  }
}

export function cookie(name: string, value: string, maxAgeS: number, path = "/"): string {
  return `${name}=${encodeURIComponent(value)}; Path=${path}; Max-Age=${Math.max(0, Math.floor(maxAgeS))}; HttpOnly; Secure; SameSite=Lax`;
}

const b64url = (b: ArrayBuffer | Uint8Array) =>
  Buffer.from(b instanceof Uint8Array ? b : new Uint8Array(b)).toString("base64url");

export function randomToken(bytes = 32): string {
  return b64url(crypto.getRandomValues(new Uint8Array(bytes)));
}

export async function pkceChallenge(verifier: string): Promise<string> {
  return b64url(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(verifier)));
}
