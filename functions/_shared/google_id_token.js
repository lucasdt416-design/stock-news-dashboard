/**
 * Checks a Google ID token before anyone is signed in with it.
 *
 * The token comes straight from Google's token endpoint, over HTTPS, in answer to a request that
 * carried the client secret and the PKCE verifier. OpenID Connect allows trusting it on that alone
 * (Core 1.0, section 3.1.3.7), but every check is made anyway, so one mistake elsewhere can't be
 * enough to sign someone in as somebody else:
 *
 *   - the signature, against Google's published keys (RS256 only; any other algorithm is refused)
 *   - iss is Google, aud is this site's client ID, azp (if present) is too
 *   - exp is in the future, iat isn't in the future
 *   - nonce is the one this sign-in started with
 *   - sub is Google's numeric account ID; the account is keyed on it, never the email
 *   - the email is kept only when Google says it's verified
 *
 * Google's keys are fetched from GOOGLE_CERTS_URL and kept in memory for as long as Google's own
 * Cache-Control says (at most a day). A key ID we haven't seen makes us fetch again, at most once
 * a minute, so a token with a made-up key ID can't be used to hammer Google.
 */

export const GOOGLE_CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs";
const ISSUERS = new Set(["accounts.google.com", "https://accounts.google.com"]);
const FETCH_TIMEOUT_MS = 8000;
const MAX_KEY_AGE_MS = 24 * 3600 * 1000;
const DEFAULT_KEY_AGE_MS = 3600 * 1000;
const REFETCH_GAP_MS = 60 * 1000;
const CLOCK_SKEW_S = 300;
const PART = /^[A-Za-z0-9_-]+$/;

let keys = { byId: new Map(), expires: 0, fetchedAt: 0 };
let fetching = null;

/** For tests: forget Google's keys. */
export function forgetGoogleKeys() {
  keys = { byId: new Map(), expires: 0, fetchedAt: 0 };
  fetching = null;
}

function bytesFromBase64url(text) {
  const plain = text.replace(/-/g, "+").replace(/_/g, "/");
  const bin = atob(plain + "=".repeat((4 - (plain.length % 4)) % 4));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

function jsonPart(text) {
  try {
    const value = JSON.parse(new TextDecoder().decode(bytesFromBase64url(text)));
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}

/** { header, payload, signed, signature } from a compact JWT, or null if it isn't one. */
export function splitJwt(token) {
  if (typeof token !== "string" || token.length > 8192) return null;
  const parts = token.split(".");
  if (parts.length !== 3 || !parts.every((p) => PART.test(p))) return null;
  const header = jsonPart(parts[0]);
  const payload = jsonPart(parts[1]);
  if (!header || !payload) return null;
  let signature;
  try { signature = bytesFromBase64url(parts[2]); } catch { return null; }
  return { header, payload, signed: new TextEncoder().encode(`${parts[0]}.${parts[1]}`), signature };
}

function maxAgeMs(response) {
  const match = /max-age=(\d+)/i.exec(response.headers.get("Cache-Control") || "");
  const ms = match ? Number(match[1]) * 1000 : DEFAULT_KEY_AGE_MS;
  return Math.min(Math.max(ms, 60 * 1000), MAX_KEY_AGE_MS);
}

async function fetchKeys(now) {
  keys.fetchedAt = now;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), FETCH_TIMEOUT_MS);
  try {
    const res = await fetch(GOOGLE_CERTS_URL, { headers: { Accept: "application/json" }, signal: controller.signal });
    if (!res.ok) return;
    const body = await res.json();
    const byId = new Map();
    for (const jwk of Array.isArray(body && body.keys) ? body.keys : []) {
      if (!jwk || jwk.kty !== "RSA" || typeof jwk.kid !== "string" || typeof jwk.n !== "string" || typeof jwk.e !== "string") continue;
      if (jwk.alg && jwk.alg !== "RS256") continue;
      if (jwk.use && jwk.use !== "sig") continue;
      try {
        const key = await crypto.subtle.importKey(
          "jwk", { kty: "RSA", n: jwk.n, e: jwk.e, alg: "RS256", ext: true },
          { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"],
        );
        byId.set(jwk.kid, key);
      } catch { /* a key we can't use is skipped */ }
    }
    if (byId.size) keys = { byId, expires: now + maxAgeMs(res), fetchedAt: now };
  } catch {
    /* Google unreachable: no keys, so no sign-in */
  } finally {
    clearTimeout(timer);
  }
}

async function keyFor(kid, now) {
  if (now >= keys.expires) keys.byId = new Map();
  // Sign-ins that arrive together wait for the same fetch rather than finding the cache empty.
  if (fetching) await fetching;
  if (!keys.byId.has(kid) && now - keys.fetchedAt >= REFETCH_GAP_MS) {
    fetching = fetchKeys(now).finally(() => { fetching = null; });
    await fetching;
  }
  return keys.byId.get(kid) || null;
}

/** The claims checks on their own. Returns { sub, email, name } or null. */
export function checkClaims(payload, { clientId, nonce, now = Date.now() }) {
  if (!payload || !clientId || !nonce) return null;
  if (!ISSUERS.has(payload.iss)) return null;
  const aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (aud.length !== 1 || aud[0] !== clientId) return null;
  if (payload.azp !== undefined && payload.azp !== clientId) return null;
  const nowS = now / 1000;
  if (typeof payload.exp !== "number" || !(payload.exp > nowS)) return null;
  if (typeof payload.iat !== "number" || payload.iat > nowS + CLOCK_SKEW_S) return null;
  if (typeof payload.nonce !== "string" || payload.nonce !== nonce) return null;
  if (typeof payload.sub !== "string" || !/^[0-9]{1,64}$/.test(payload.sub)) return null;
  const verified = payload.email_verified === true || payload.email_verified === "true";
  const email = verified && typeof payload.email === "string" ? payload.email : "";
  return {
    sub: payload.sub,
    email: email.replace(/[\u0000-\u001f\u007f]+/g, "").slice(0, 254),
    name: String(payload.name || "").replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, 100),
  };
}

/** The Google account an ID token is for, or null if the signature or any claim fails. */
export async function verifyIdToken(token, { clientId, nonce, now = Date.now() }) {
  const jwt = splitJwt(token);
  if (!jwt) return null;
  const { header } = jwt;
  if (header.alg !== "RS256" || typeof header.kid !== "string" || !header.kid || header.kid.length > 200) return null;
  if (header.crit !== undefined || header.jku !== undefined || header.jwk !== undefined || header.x5u !== undefined) return null;
  const key = await keyFor(header.kid, now);
  if (!key) return null;
  let good = false;
  try {
    good = await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, jwt.signature, jwt.signed);
  } catch {
    good = false;
  }
  if (!good) return null;
  return checkClaims(jwt.payload, { clientId, nonce, now });
}
