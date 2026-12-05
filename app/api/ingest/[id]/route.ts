import { proxyBackend } from "../../backend";

export const dynamic = "force-dynamic";

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const {id} = await params;
  if (!/^[A-Za-z0-9_-]{1,120}$/.test(id)) {
    return Response.json({detail: "Invalid document ID."}, {status: 400});
  }
  return proxyBackend(request, "/ingest/" + id);
}
