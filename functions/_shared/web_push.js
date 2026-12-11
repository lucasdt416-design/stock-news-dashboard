/**
 * Web Push with no outside library: the message is encrypted for the one device that asked for
 * it (RFC 8291, "aes128gcm") and the request is signed with this site's own key (VAPID, RFC 8292),
 * using only the Web Crypto API that Cloudflare Workers and Node both have.
 *
 * The push service (Google's, Apple's, Mozilla's or Microsoft's) only ever sees encrypted bytes,
 * the device's address and this site's public key. It can't read the alert.
 */

const enc = new TextEncoder();
const RECORD_SIZE = 4096;
// Each browser's own push service. Subscriptions anywhere else are refused, so the server never
// sends requests to an address someone made up (SSRF).
const PUSH_HOSTS = ["fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com"];
const PUSH_HOST_ENDINGS = [".notify.windows.com", ".push.apple.com"];

export function fromBase64url(text) {
  const clean = String(text || "");
  if (!/^[A-Za-z0-9_-]*$/.test(clean)) return null;
  const padded = clean.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((clean.length + 3) % 4);
  try {
    const raw = atob(padded);
    const out = new Uint8Array(raw.length);
    for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

export function toBase64url(bytes) {
  let text = "";
  for (const b of new Uint8Array(bytes)) text += String.fromCharCode(b);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function concat(...parts) {
  const out = new Uint8Array(parts.reduce((n, p) => n + p.byteLength, 0));
  let at = 0;
  for (const p of parts) { out.set(new Uint8Array(p), at); at += p.byteLength; }
  return out;
}

/** An https address at a browser's push service, with no port, user name or password. */
export function pushEndpointOk(endpoint) {
  let url;
  try { url = new URL(String(endpoint || "")); } catch { return false; }
  if (url.protocol !== "https:" || url.port || url.username || url.password) return false;
  if (String(endpoint).length > 1000) return false;
  const host = url.hostname.toLowerCase();
  return PUSH_HOSTS.includes(host) || PUSH_HOST_ENDINGS.some(end => host.endsWith(end) && host.length > end.length);
}

/** The device's public key (65 bytes, uncompressed P-256) and auth secret (16 bytes), checked. */
export function deviceKeysOk(p256dh, auth) {
  const key = fromBase64url(p256dh);
  const secret = fromBase64url(auth);
  return Boolean(key && key.length === 65 && key[0] === 4 && secret && secret.length === 16);
}

async function hkdf(salt, ikm, info, bytes) {
  const key = await crypto.subtle.importKey("raw", ikm, "HKDF", false, ["deriveBits"]);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: "HKDF", hash: "SHA-256", salt, info }, key, bytes * 8));
}

/**
 * The encrypted body for one device (RFC 8291 section 3 and RFC 8188).
 *   keys and salt are for tests only: each real message gets a fresh key pair and salt.
 */
export async function encryptForDevice(plaintext, p256dh, auth, { keys, salt } = {}) {
  const uaPublic = fromBase64url(p256dh);
  const authSecret = fromBase64url(auth);
  if (!deviceKeysOk(p256dh, auth)) throw new Error("bad device keys");
  const own = keys || await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
  const asPublic = new Uint8Array(await crypto.subtle.exportKey("raw", own.publicKey));
  const device = await crypto.subtle.importKey("raw", uaPublic, { name: "ECDH", namedCurve: "P-256" }, false, []);
  const shared = new Uint8Array(await crypto.subtle.deriveBits({ name: "ECDH", public: device }, own.privateKey, 256));
  const ikm = await hkdf(authSecret, shared, concat(enc.encode("WebPush: info\0"), uaPublic, asPublic), 32);
  const saltBytes = salt || crypto.getRandomValues(new Uint8Array(16));
  const cek = await hkdf(saltBytes, ikm, enc.encode("Content-Encoding: aes128gcm\0"), 16);
  const nonce = await hkdf(saltBytes, ikm, enc.encode("Content-Encoding: nonce\0"), 12);
  const body = typeof plaintext === "string" ? enc.encode(plaintext) : new Uint8Array(plaintext);
  // One record: the message, then the 0x02 that marks the last record, then the 16-byte tag.
  if (body.length + 1 + 16 > RECORD_SIZE) throw new Error("message too long");
  const aes = await crypto.subtle.importKey("raw", cek, "AES-GCM", false, ["encrypt"]);
  const sealed = new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce }, aes, concat(body, new Uint8Array([2]))));
  const header = new Uint8Array(16 + 4 + 1);
  header.set(saltBytes, 0);
  new DataView(header.buffer).setUint32(16, RECORD_SIZE);
  header[20] = asPublic.length;
  return concat(header, asPublic, sealed);
}

/** The site's VAPID keys from its settings, checked: a 65-byte public key and a 32-byte private one. */
export function vapidFrom(env) {
  const publicKey = String((env && env.VAPID_PUBLIC_KEY) || "").trim();
  const privateKey = String((env && env.VAPID_PRIVATE_KEY) || "").trim();
  const subject = String((env && env.VAPID_SUBJECT) || "").trim();
  const pub = fromBase64url(publicKey);
  const priv = fromBase64url(privateKey);
  if (!pub || pub.length !== 65 || pub[0] !== 4 || !priv || priv.length !== 32) return null;
  if (!/^(mailto:[^\s@]+@[^\s@]+|https:\/\/[^\s]+)$/.test(subject)) return null;
  return { publicKey, privateKey, subject };
}

/** The Authorization header that proves the message comes from this site (RFC 8292). */
export async function vapidAuthorization(endpoint, vapid, now = Date.now()) {
  const pub = fromBase64url(vapid.publicKey);
  const jwk = { kty: "EC", crv: "P-256", x: toBase64url(pub.slice(1, 33)), y: toBase64url(pub.slice(33, 65)), d: vapid.privateKey, ext: true };
  const key = await crypto.subtle.importKey("jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]);
  const head = toBase64url(enc.encode(JSON.stringify({ typ: "JWT", alg: "ES256" })));
  const claims = toBase64url(enc.encode(JSON.stringify({
    aud: new URL(endpoint).origin,
    exp: Math.floor(now / 1000) + 12 * 3600,
    sub: vapid.subject,
  })));
  const signature = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, key, enc.encode(`${head}.${claims}`));
  return `vapid t=${head}.${claims}.${toBase64url(signature)}, k=${vapid.publicKey}`;
}

/**
 * Sends one message to one device. Returns the push service's status: 201 means accepted, 404 and
 * 410 mean the device has gone (the subscription should be deleted).
 */
export async function sendPush(sub, message, vapid, { fetchImpl = fetch, now = Date.now(), ttl = 86400 } = {}) {
  if (!pushEndpointOk(sub.endpoint)) return 0;
  const body = await encryptForDevice(JSON.stringify(message), sub.p256dh, sub.auth);
  const res = await fetchImpl(sub.endpoint, {
    method: "POST",
    redirect: "manual",
    headers: {
      Authorization: await vapidAuthorization(sub.endpoint, vapid, now),
      "Content-Encoding": "aes128gcm",
      "Content-Type": "application/octet-stream",
      TTL: String(ttl),
      Urgency: "normal",
    },
    body,
  });
  return res.status;
}
