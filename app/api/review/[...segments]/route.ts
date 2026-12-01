import type { NextRequest } from "next/server";

type Context = RouteContext<"/api/review/[...segments]">;

async function forward(request: NextRequest, context: Context) {
  const { segments } = await context.params;
  if (!segments.every((segment) => /^[a-zA-Z0-9_-]+$/.test(segment))) {
    return Response.json({ detail: "Invalid review resource." }, { status: 400 });
  }
  const origin = process.env.REFERRAL_API_URL ?? "http://127.0.0.1:8000";
  const path = "/api/v1/review/" + segments.join("/") + request.nextUrl.search;
  const headers = new Headers();
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const options: RequestInit & { duplex?: "half" } = {
    method: request.method, headers, cache: "no-store", signal: request.signal,
  };
  if (request.method === "POST") {
    options.body = request.body;
    options.duplex = "half";
  }
  try {
    const upstream = await fetch(new URL(path, origin), options);
    return new Response(upstream.body, {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "application/json",
        "cache-control": "no-store",
      },
    });
  } catch {
    return Response.json(
      { detail: "The verification API is unavailable. Start the local backend and retry." },
      { status: 502 },
    );
  }
}

export const GET = forward;
export const POST = forward;
