import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function GET(request: Request, { params }: { params: { resource: string } }) {
  switch (params.resource) {
    case "documents":
      return proxyBackend(request, "/documents");
    case "session":
      return proxyBackend(request, "/session");
    case "research-summary":
      return proxyBackend(request, "/research-summary");
    case "system":
      return proxyBackend(request, "/system");
    case "vector-stats":
      return proxyBackend(request, "/vector-stats");
    default:
      return new Response(null, { status: 404 });
  }
}
