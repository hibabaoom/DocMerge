export class WindowRateLimiter {
  constructor(limit, windowMs, maxClients = 4096) {
    this.limit = limit;
    this.windowMs = windowMs;
    this.maxClients = maxClients;
    this.attemptsByClient = new Map();
  }

  allow(key, now = Date.now()) {
    let attempts = this.attemptsByClient.get(key);
    if (!attempts) {
      if (this.attemptsByClient.size >= this.maxClients) this.removeExpired(now);
      if (this.attemptsByClient.size >= this.maxClients) return false;
      attempts = [];
      this.attemptsByClient.set(key, attempts);
    }

    const cutoff = now - this.windowMs;
    while (attempts.length && attempts[0] <= cutoff) attempts.shift();
    if (attempts.length >= this.limit) return false;
    attempts.push(now);
    return true;
  }

  removeExpired(now) {
    const cutoff = now - this.windowMs;
    for (const [key, attempts] of this.attemptsByClient) {
      while (attempts.length && attempts[0] <= cutoff) attempts.shift();
      if (!attempts.length) this.attemptsByClient.delete(key);
    }
  }
}

export function getClientKey(headers) {
  const forwardedIp = headers.get("x-real-ip")
    || headers.get("x-forwarded-for")?.split(",", 1)[0].trim();
  return forwardedIp || "unknown";
}
