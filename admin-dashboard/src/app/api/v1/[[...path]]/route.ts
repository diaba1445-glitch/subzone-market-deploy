import { NextRequest, NextResponse } from "next/server";

// Target backend URL:
// Prioritizes BACKEND_INTERNAL_URL (e.g. Railway private container networking:
// http://subzone-market-deploy.railway.internal:8000), then NEXT_PUBLIC_API_BASE_URL,
// and finally the public production backend URL.
const BACKEND_URL =
  process.env.BACKEND_INTERNAL_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "https://subzone-market-deploy-production-8c36.up.railway.app";

export const dynamic = "force-dynamic";

async function proxyRequest(
  req: NextRequest,
  { params }: { params: Promise<{ path?: string[] }> }
) {
  const resolvedParams = await params;
  const pathSegments = resolvedParams?.path || [];
  const subPath = pathSegments.join("/");
  const search = req.nextUrl.search || "";

  const backendBase = BACKEND_URL.trim().replace(/\/+$/, "");
  const targetUrl = `${backendBase}/api/v1/${subPath}${search}`;

  // Forward incoming headers to backend
  const forwardHeaders = new Headers();
  req.headers.forEach((value, key) => {
    const lowerKey = key.toLowerCase();
    // Exclude hop-by-hop headers that the node/fetch runtime must control
    if (
      ![
        "host",
        "connection",
        "keep-alive",
        "transfer-encoding",
        "te",
        "trailer",
      ].includes(lowerKey)
    ) {
      forwardHeaders.set(key, value);
    }
  });

  // Preserve real client IP for backend audit logging
  const clientIp =
    req.headers.get("x-forwarded-for") || req.headers.get("x-real-ip");
  if (clientIp) {
    forwardHeaders.set("x-forwarded-for", clientIp);
  }

  // Set Host header matching the backend destination
  try {
    const parsedTarget = new URL(targetUrl);
    forwardHeaders.set("host", parsedTarget.host);

    // If the browser request originated from the dashboard itself (same-origin to this BFF proxy),
    // omit the Origin header from the internal backend call so backend CSRF/CORS filters do not
    // misidentify internal server-to-server proxy traffic as an unauthorized cross-origin request.
    const incomingOrigin = req.headers.get("origin");
    const host = req.headers.get("host");
    if (incomingOrigin && host) {
      try {
        const originHost = new URL(incomingOrigin).host;
        if (originHost === host) {
          forwardHeaders.delete("origin");
        }
      } catch {
        // Ignore URL parse edge case
      }
    }
  } catch {
    // Ignore URL parse edge case
  }

  // Read request body for non-GET/HEAD methods
  let body: ArrayBuffer | undefined = undefined;
  if (req.method !== "GET" && req.method !== "HEAD") {
    try {
      body = await req.arrayBuffer();
    } catch {
      body = undefined;
    }
  }

  try {
    const backendResponse = await fetch(targetUrl, {
      method: req.method,
      headers: forwardHeaders,
      body: body && body.byteLength > 0 ? body : undefined,
      redirect: "manual",
    });

    // Prepare response headers for client
    const responseHeaders = new Headers();
    backendResponse.headers.forEach((value, key) => {
      const lowerKey = key.toLowerCase();
      // Skip transport-specific headers managed by Next.js
      if (
        ![
          "content-encoding",
          "content-length",
          "transfer-encoding",
          "connection",
        ].includes(lowerKey)
      ) {
        responseHeaders.append(key, value);
      }
    });

    // CRITICAL: Handle Set-Cookie headers properly.
    // Use getSetCookie() to retrieve individual Set-Cookie strings so multiple cookies
    // (such as subzone_admin_session and subzone_csrf_token) are never joined with commas,
    // and are delivered as FIRST-PARTY cookies on the frontend domain.
    if (typeof backendResponse.headers.getSetCookie === "function") {
      const cookies = backendResponse.headers.getSetCookie();
      if (cookies.length > 0) {
        responseHeaders.delete("set-cookie");
        cookies.forEach((cookieStr) => {
          responseHeaders.append("set-cookie", cookieStr);
        });
      }
    }

    const responseBody = await backendResponse.arrayBuffer();
    return new NextResponse(responseBody, {
      status: backendResponse.status,
      statusText: backendResponse.statusText,
      headers: responseHeaders,
    });
  } catch (error) {
    console.error(`[API Proxy Error] ${req.method} ${targetUrl}:`, error);
    return NextResponse.json(
      { detail: "Could not connect to backend administration service." },
      { status: 502 }
    );
  }
}

export const GET = proxyRequest;
export const POST = proxyRequest;
export const PUT = proxyRequest;
export const PATCH = proxyRequest;
export const DELETE = proxyRequest;
export const OPTIONS = proxyRequest;
export const HEAD = proxyRequest;
