import { NextResponse } from "next/server";

export function POST(request: Request) {
  const host = request.headers.get("host");
  const protocol =
    request.headers.get("x-forwarded-proto") ??
    new URL(request.url).protocol.slice(0, -1);
  const fetchSite = request.headers.get("sec-fetch-site");
  if (
    !host ||
    (protocol !== "http" && protocol !== "https") ||
    request.headers.get("origin") !== `${protocol}://${host}` ||
    (fetchSite !== null && fetchSite !== "same-origin")
  ) {
    return new Response(null, { status: 403 });
  }

  // The Gateway issues these as host-only cookies at /. The frontend can
  // expire the same browser session while the Gateway cannot answer.
  const response = new NextResponse(null, {
    status: 303,
    headers: { Location: "/login?signed_out=1", "Cache-Control": "no-store" },
  });
  const expiry = {
    path: "/",
    secure: protocol === "https",
    maxAge: 0,
    expires: new Date(0),
  };
  response.cookies.set("access_token", "", {
    ...expiry,
    httpOnly: true,
    sameSite: "lax",
  });
  response.cookies.set("deerflow_session_persistent", "", {
    ...expiry,
    httpOnly: true,
    sameSite: "lax",
  });
  response.cookies.set("csrf_token", "", { ...expiry, sameSite: "strict" });
  return response;
}
