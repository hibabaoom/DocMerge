import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import test from "node:test";

import { WindowRateLimiter } from "../lib/rate-limit.js";
import {
  SESSION_COOKIE_NAME,
  uploadPathBelongsToSession,
  validateSessionCookie,
} from "../lib/session.js";

const signingSecret = "a sufficiently long test-only session signing secret";
const sessionId = "0123456789abcdef0123456789abcdef";

function cookieFor(expiresAt) {
  const payload = `${expiresAt}.${sessionId}`;
  const signature = createHmac("sha256", signingSecret).update(payload).digest("hex");
  return `${SESSION_COOKIE_NAME}=${payload}.${signature}`;
}

test("session cookie verification accepts valid signed sessions only", () => {
  const now = 1_800_000_000;
  const validCookie = cookieFor(now + 600);
  process.env.DOCMERGE_SESSION_SECRET = signingSecret;

  assert.equal(validateSessionCookie(validCookie, now)?.id, sessionId);
  assert.equal(validateSessionCookie(`${validCookie}x`, now), null);
  assert.equal(validateSessionCookie(cookieFor(now), now), null);
  delete process.env.DOCMERGE_SESSION_SECRET;
});

test("upload paths stay within the authenticated session folder", () => {
  assert.equal(uploadPathBelongsToSession(`docmerge/${sessionId}/scan.jpg`, sessionId), true);
  assert.equal(uploadPathBelongsToSession(`docmerge/${sessionId}/../other.pdf`, sessionId), false);
  assert.equal(uploadPathBelongsToSession(`docmerge/${sessionId}/nested/scan.png`, sessionId), false);
  assert.equal(uploadPathBelongsToSession(`docmerge/another-session/scan.png`, sessionId), false);
});

test("rate limiter blocks bursts and admits requests after its window", () => {
  const limiter = new WindowRateLimiter(2, 1000);

  assert.equal(limiter.allow("client", 100), true);
  assert.equal(limiter.allow("client", 200), true);
  assert.equal(limiter.allow("client", 300), false);
  assert.equal(limiter.allow("client", 1200), true);
});
