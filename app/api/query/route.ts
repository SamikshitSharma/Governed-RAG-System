import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function POST(request: Request) {
  return proxyBackend(request, "/query");
}
