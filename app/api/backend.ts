function backendUrl(path: string): URL {
  const base = new URL(process.env.BACKEND_API_BASE_URL ?? "http://127.0.0.1:8000");
  if (
    !["http:", "https:"].includes(base.protocol) ||
    // In the release the API is the container named api, on a network that only the release containers share.
    !(["127.0.0.1", "[::1]", "localhost"].includes(base.hostname) ||
      (process.env.GOVERNED_RAG_RELEASE === "1" && base.origin === "http://api:8000")) ||
    base.username ||
    base.password
  ) {
    throw new Error("Expected a loopback or release backend URL.");
  }
  return new URL(path, base);
}

async function boundedBody(request: Request, limit: number): Promise<ArrayBuffer | undefined> {
  if (!request.body) return undefined;
  const reader = request.body.getReader();
  const parts: Uint8Array[] = [];
  let length = 0;
  try {
    for (;;) {
      const result = await reader.read();
      if (result.done) break;
      length += result.value.length;
      if (length > limit) throw new RangeError("Request body too large.");
      parts.push(result.value);
    }
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
  const combined = new Uint8Array(length);
  let offset = 0;
  for (const part of parts) {
    combined.set(part, offset);
    offset += part.length;
  }
  return combined.buffer;
}

export async function proxyBackend(request: Request, path: string, bodyLimit = 32 * 1024) {
  try {
    const headers = new Headers();
    for (const name of ["authorization", "content-type", "accept", "x-synthetic-research",
                        "origin", "sec-fetch-site", "x-governed-csrf", "x-governed-session", "x-governed-tls"]) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    if (headers.get("x-governed-tls") === "https") {
      const cookies = request.headers.get("cookie")?.split(";").map(cookie => cookie.trim()) ?? [];
      const sessions = cookies.filter(cookie => cookie.startsWith("__Host-grag-session="));
      if (sessions.length === 1 && /^__Host-grag-session=[A-Za-z0-9_-]{43}$/.test(sessions[0])) {
        headers.set("cookie", sessions[0]);
      }
    }
    const response = await fetch(backendUrl(path), {
      method: request.method,
      headers,
      body: request.method === "POST" ? await boundedBody(request, bodyLimit) : undefined,
      cache: "no-store",
      redirect: "error",
      signal: request.signal,
    });
    const resultHeaders = new Headers({ "Cache-Control": "no-store" });
    for (const name of ["content-type", "www-authenticate", "x-request-id"]) {
      const value = response.headers.get(name);
      if (value) resultHeaders.set(name, value);
    }
    return new Response(response.body, { status: response.status, headers: resultHeaders });
  } catch (error) {
    if (error instanceof RangeError) {
      return Response.json({ detail: "Request is too large." }, { status: 413, headers: { "Cache-Control": "no-store" } });
    }
    return Response.json(
      { detail: "Local backend unavailable." },
      { status: 502, headers: { "Cache-Control": "no-store" } },
    );
  }
}
