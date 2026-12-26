import { proxyBackend } from "../backend";

export const dynamic = "force-dynamic";

export async function GET(request: Request, { params }: { params: Promise<{ resource: string }> }) {
  const {resource} = await params;
  switch (resource) {
    case "catalog":
    case "catalog-audit":
    case "decision-audit":
      return proxyBackend(request, "/" + resource);
    case "catalog-history":
    case "catalog-citation":
      return proxyBackend(request, "/" + resource + new URL(request.url).search);
    case "documents":
      return proxyBackend(request, "/documents");
    case "session":
    case "identity-mode":
      return proxyBackend(request, "/" + resource);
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

export async function POST(request: Request, { params }: { params: Promise<{ resource: string }> }) {
  const {resource} = await params;
  switch (resource) {
    case "catalog":
      return proxyBackend(request, "/catalog", 36 * 1024);
    case "session-revoke":
      return proxyBackend(request, "/session-revoke");
    default:
      return new Response(null, { status: 404 });
  }
}
