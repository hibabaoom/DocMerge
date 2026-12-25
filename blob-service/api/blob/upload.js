import { handleUpload } from "@vercel/blob/client";
import { getClientKey, WindowRateLimiter } from "../../lib/rate-limit.js";
import {
  UploadAuthorizationError,
  uploadPathBelongsToSession,
  validateSessionCookie,
} from "../../lib/session.js";

const MAX_FILE_BYTES = 20 * 1024 * 1024;
const TOKEN_TTL_MS = 5 * 60 * 1000;
const ALLOWED_CONTENT_TYPES = ["image/jpeg", "image/png", "application/pdf"];
const tokenRateLimiter = new WindowRateLimiter(25, 60_000);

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

  let body;
  try {
    body = await request.json();
  } catch {
    return jsonResponse({ detail: "The upload request is invalid." }, 400);
  }

  try {
    const result = await handleUpload({
      body,
      request,
      onBeforeGenerateToken: async (pathname) => {
        const session = validateSessionCookie(request.headers.get("cookie"));
        if (!session) {
          throw new UploadAuthorizationError(
            401,
            "Your upload access has expired. Verify the access code again.",
          );
        }
        if (!uploadPathBelongsToSession(pathname, session.id)) {
          throw new UploadAuthorizationError(403, "This upload path isn't authorized.");
        }
        if (!tokenRateLimiter.allow(getClientKey(request.headers))) {
          throw new UploadAuthorizationError(
            429,
            "Too many uploads were started. Please wait a moment and try again.",
          );
        }
        if (!process.env.BLOB_READ_WRITE_TOKEN) {
          throw new UploadAuthorizationError(
            503,
            "Private upload storage isn't configured yet. Please contact the site owner.",
          );
        }

        return {
          allowedContentTypes: ALLOWED_CONTENT_TYPES,
          maximumSizeInBytes: MAX_FILE_BYTES,
          validUntil: Date.now() + TOKEN_TTL_MS,
          addRandomSuffix: true,
        };
      },
      onUploadCompleted: async () => {},
    });
    return jsonResponse(result);
  } catch (error) {
    if (error instanceof UploadAuthorizationError) {
      return jsonResponse({ detail: error.message }, error.statusCode);
    }
    console.error(
      "Blob upload authorization failed:",
      error instanceof Error ? error.name : "UnknownError",
    );
    return jsonResponse(
      { detail: "DocMerge couldn't authorize this upload. Please try again." },
      500,
    );
  }
}
