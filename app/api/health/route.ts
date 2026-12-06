import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function GET(request: Request) {
  return proxyBackend(request, process.env.GOVERNED_RAG_RELEASE === "1" ? "/ready" : "/health");
}
