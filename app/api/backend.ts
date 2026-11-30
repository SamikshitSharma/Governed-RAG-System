function backendUrl(path: string): URL {
  const base = new URL(process.env.BACKEND_API_BASE_URL ?? "http://127.0.0.1:8000");
  if (
    !["http:", "https:"].includes(base.protocol) ||
    !["127.0.0.1", "[::1]", "localhost"].includes(base.hostname) ||
    base.username ||
    base.password
  ) {
    throw new Error("Expected a loopback backend URL.");
  }
  return new URL(path, base);
}

export async function proxyBackend(request: Request, path: string) {
  try {
    const headers = new Headers();
    for (const name of ["authorization", "content-type", "accept"]) {
      const value = request.headers.get(name);
      if (value) headers.set(name, value);
    }
    const response = await fetch(backendUrl(path), {
      method: request.method,
      headers,
      body: request.method === "POST" ? await request.text() : undefined,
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
  } catch {
    return Response.json(
      { detail: "Local backend unavailable." },
      { status: 502, headers: { "Cache-Control": "no-store" } },
    );
  }
}
