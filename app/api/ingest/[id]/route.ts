import { proxyBackend } from "../../backend";

export const dynamic = "force-dynamic";

export function DELETE(request: Request, { params }: { params: { id: string } }) {
  if (!/^[A-Za-z0-9_-]{1,120}$/.test(params.id)) {
    return Response.json({detail: "Invalid document ID."}, {status: 400});
  }
  return proxyBackend(request, "/ingest/" + params.id);
}