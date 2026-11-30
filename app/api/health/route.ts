import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function GET(request: Request) {
  return proxyBackend(request, "/health");
}
