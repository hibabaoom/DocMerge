import { createHmac, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE_NAME = "docmerge_upload_session";
export const SESSION_TTL_SECONDS = 15 * 60;

export class UploadAuthorizationError extends Error {
  constructor(statusCode, message) {
    super(message);
    this.statusCode = statusCode;
  }
}

export function validateSessionCookie(cookieHeader, now = Math.floor(Date.now() / 1000)) {
  const signingSecret = process.env.DOCMERGE_SESSION_SECRET;
  if (!signingSecret || signingSecret.length < 32 || !cookieHeader) return null;

  const cookieValue = cookieHeader
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith(`${SESSION_COOKIE_NAME}=`))
    ?.slice(SESSION_COOKIE_NAME.length + 1);
  if (!cookieValue) return null;

  const parts = cookieValue.split(".");
  if (parts.length !== 3) return null;
  const [expiresText, sessionId, signature] = parts;
  if (!/^\d+$/.test(expiresText) || !/^[a-f0-9]{32}$/.test(sessionId) || !/^[a-f0-9]{64}$/.test(signature)) {
    return null;
  }

  const expiresAt = Number(expiresText);
  if (
    !Number.isSafeInteger(expiresAt)
    || expiresAt <= now
    || expiresAt > now + SESSION_TTL_SECONDS + 1
  ) {
    return null;
  }

  const payload = `${expiresText}.${sessionId}`;
  const expected = createHmac("sha256", signingSecret).update(payload).digest();
  const received = Buffer.from(signature, "hex");
  if (expected.length !== received.length || !timingSafeEqual(expected, received)) return null;
  return { id: sessionId, expiresAt };
}

export function uploadPathBelongsToSession(pathname, sessionId) {
  if (typeof pathname !== "string") return false;
  const prefix = `docmerge/${sessionId}/`;
  if (!pathname.startsWith(prefix)) return false;
  const filename = pathname.slice(prefix.length);
  return Boolean(
    filename
    && !filename.includes("/")
    && !filename.includes("\\")
    && filename !== "."
    && filename !== ".."
    && /\.(?:jpe?g|png|pdf)$/i.test(filename),
  );
}
