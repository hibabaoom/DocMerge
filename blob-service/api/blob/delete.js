import { del } from "@vercel/blob";
import { getClientKey, WindowRateLimiter } from "../../lib/rate-limit.js";
import {
  uploadPathBelongsToSession,
  validateSessionCookie,
} from "../../lib/session.js";

const MAX_FILES = 20;
const deleteRateLimiter = new WindowRateLimiter(10, 60_000);

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return Response.json(body, {
    status,
    headers: {
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      ...extraHeaders,
    },
  });
}

export default async function handler(request) {
  if (request.method !== "POST") {
    return jsonResponse({ detail: "Method not allowed." }, 405, { Allow: "POST" });
  }

  const session = validateSessionCookie(request.headers.get("cookie"));
  if (!session) {
    return jsonResponse({ detail: "Verify the upload access code before continuing." }, 401);
  }
  if (!deleteRateLimiter.allow(getClientKey(request.headers))) {
    return jsonResponse(
      { detail: "Too many cleanup requests. Please wait a moment and try again." },
      429,
      { "Retry-After": "60" },
    );
  }

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ detail: "The cleanup request is invalid." }, 400);
  }

  if (
    !body
    || !Array.isArray(body.pathnames)
    || body.pathnames.length > MAX_FILES
    || body.pathnames.some(
      (pathname) => !uploadPathBelongsToSession(pathname, session.id),
    )
  ) {
    return jsonResponse({ detail: "The cleanup request is invalid." }, 422);
  }

  try {
    if (body.pathnames.length) await del(body.pathnames, { access: "private" });
  } catch (error) {
    console.error(
      "Private source cleanup failed:",
      error instanceof Error ? error.name : "UnknownError",
    );
    return jsonResponse(
      { detail: "DocMerge couldn't remove the temporary uploads. Please try again." },
      503,
    );
  }
  return jsonResponse({ deleted: body.pathnames.length });
}
