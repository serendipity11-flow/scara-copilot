import { authConfig, currentUser } from "@/lib/auth";

export async function GET(req: Request): Promise<Response> {
  const user = await currentUser(req);
  if (!user) return Response.json({ signedIn: false, configured: authConfig() !== null }, { status: 401 });
  return Response.json({ signedIn: true, username: user.username, exp: user.exp });
}
