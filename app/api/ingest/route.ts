import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function POST(request: Request) {
  return proxyBackend(request, "/ingest", 2 * 1024 * 1024 + 16384);
}