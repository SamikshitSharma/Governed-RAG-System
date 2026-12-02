import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export function GET(request: Request, { params }: { params: { resource: string } }) {
  switch (params.resource) {
    case "catalog":
    case "catalog-audit":
      return proxyBackend(request, "/" + params.resource);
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

export function POST(request: Request, { params }: { params: { resource: string } }) {
  switch (params.resource) {
    case "catalog":
      return proxyBackend(request, "/catalog", 36 * 1024);
    case "session-revoke":
      return proxyBackend(request, "/session-revoke");
    default:
      return new Response(null, { status: 404 });
  }
}
