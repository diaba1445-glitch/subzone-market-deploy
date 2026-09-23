import { NextRequest, NextResponse } from "next/server";

const BACKEND_URL =
  process.env.BACKEND_INTERNAL_URL ||
  process.env.NEXT_PUBLIC_API_BASE_URL ||
  "https://subzone-market-deploy-production-8c36.up.railway.app";

export const dynamic = "force-dynamic";

async function proxyUpload(
  req: NextRequest,
  { params }: { params: Promise<{ path?: string[] }> }
) {
  const resolvedParams = await params;
  const pathSegments = resolvedParams?.path || [];
  const subPath = pathSegments.join("/");

  // Prevent path traversal
  if (subPath.includes("..")) {
    return new NextResponse("Forbidden", { status: 403 });
  }

  const backendBase = BACKEND_URL.trim().replace(/\/+$/, "");
  const targetUrl = `${backendBase}/uploads/${subPath}`;

  try {
    const backendResponse = await fetch(targetUrl, {
      method: req.method,
      headers: {
        Accept: req.headers.get("accept") || "*/*",
      },
      redirect: "manual",
    });

    if (!backendResponse.ok) {
      return new NextResponse(null, { status: backendResponse.status });
    }

    const contentType = backendResponse.headers.get("content-type") || "application/octet-stream";
    const body = await backendResponse.arrayBuffer();

    return new NextResponse(body, {
      status: 200,
      headers: {
        "Content-Type": contentType,
        "Cache-Control": "public, max-age=31536000, immutable",
      },
    });
  } catch (err) {
    console.error("Failed to proxy upload asset:", err);
    return new NextResponse("Not Found", { status: 404 });
  }
}

export const GET = proxyUpload;
export const HEAD = proxyUpload;
