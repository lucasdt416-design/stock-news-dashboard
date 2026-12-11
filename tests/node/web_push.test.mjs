// Run with: node --test tests/node/web_push.test.mjs
// Web Push from scratch: the encryption is checked by decrypting with Node's own crypto, following
// RFC 8291 step by step, and the VAPID signature by verifying it with the public key.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import { test } from "node:test";

import {
  deviceKeysOk, encryptForDevice, fromBase64url, pushEndpointOk, sendPush, toBase64url, vapidAuthorization, vapidFrom,
} from "../../functions/_shared/web_push.js";

function device() {
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.generateKeys();
  const auth = crypto.randomBytes(16);
  return { ecdh, p256dh: toBase64url(ecdh.getPublicKey()), auth: toBase64url(auth), authBytes: auth };
}

/** RFC 8291 section 3 and RFC 8188, as the browser does it. */
function decrypt(body, dev) {
  const buf = Buffer.from(body);
  const salt = buf.subarray(0, 16);
  const rs = buf.readUInt32BE(16);
  const idlen = buf[20];
  const asPublic = buf.subarray(21, 21 + idlen);
  const sealed = buf.subarray(21 + idlen);
  const secret = dev.ecdh.computeSecret(asPublic);
  const keyInfo = Buffer.concat([Buffer.from("WebPush: info\0"), dev.ecdh.getPublicKey(), asPublic]);
  const ikm = Buffer.from(crypto.hkdfSync("sha256", secret, dev.authBytes, keyInfo, 32));
  const cek = Buffer.from(crypto.hkdfSync("sha256", ikm, salt, Buffer.from("Content-Encoding: aes128gcm\0"), 16));
  const nonce = Buffer.from(crypto.hkdfSync("sha256", ikm, salt, Buffer.from("Content-Encoding: nonce\0"), 12));
  const decipher = crypto.createDecipheriv("aes-128-gcm", cek, nonce);
  decipher.setAuthTag(sealed.subarray(sealed.length - 16));
  const padded = Buffer.concat([decipher.update(sealed.subarray(0, sealed.length - 16)), decipher.final()]);
  let end = padded.length - 1;
  while (end >= 0 && padded[end] === 0) end -= 1;
  assert.equal(padded[end], 2, "a single record ends with the 0x02 delimiter");
  return { text: padded.subarray(0, end).toString("utf8"), rs, idlen };
}

function vapidKeys() {
  const pair = crypto.generateKeyPairSync("ec", { namedCurve: "P-256" });
  const jwk = pair.privateKey.export({ format: "jwk" });
  const raw = Buffer.concat([Buffer.from([4]), Buffer.from(jwk.x, "base64url"), Buffer.from(jwk.y, "base64url")]);
  return { pair, env: { VAPID_PUBLIC_KEY: raw.toString("base64url"), VAPID_PRIVATE_KEY: jwk.d, VAPID_SUBJECT: "mailto:alerts@example.com" } };
}

test("a message encrypted for a device decrypts with that device's keys, and only theirs", async () => {
  const dev = device();
  const message = JSON.stringify({ title: "NVDA beat earnings estimates by 7%", body: "Open your StockPulse briefing for the details." });
  const body = await encryptForDevice(message, dev.p256dh, dev.auth);
  const out = decrypt(body, dev);
  assert.equal(out.text, message);
  assert.equal(out.rs, 4096);
  assert.equal(out.idlen, 65);
  // Each message gets its own salt and server key, so the same text never looks the same twice.
  const again = await encryptForDevice(message, dev.p256dh, dev.auth);
  assert.notDeepEqual(Buffer.from(again), Buffer.from(body));
  assert.throws(() => decrypt(body, device()));
});

test("the VAPID header is a valid ES256 token for the push service's own origin, short-lived", async () => {
  const { pair, env } = vapidKeys();
  const vapid = vapidFrom(env);
  assert.ok(vapid);
  const now = 1_765_000_000_000;
  const header = await vapidAuthorization("https://fcm.googleapis.com/fcm/send/abc:def", vapid, now);
  const [, token, key] = /^vapid t=([^,]+), k=(.+)$/.exec(header);
  assert.equal(key, env.VAPID_PUBLIC_KEY);
  const [head, claims, signature] = token.split(".");
  assert.ok(crypto.verify("sha256", Buffer.from(`${head}.${claims}`), { key: pair.publicKey, dsaEncoding: "ieee-p1363" }, Buffer.from(signature, "base64url")));
  assert.deepEqual(JSON.parse(Buffer.from(head, "base64url")), { typ: "JWT", alg: "ES256" });
  const c = JSON.parse(Buffer.from(claims, "base64url"));
  assert.equal(c.aud, "https://fcm.googleapis.com");
  assert.equal(c.sub, "mailto:alerts@example.com");
  assert.equal(c.exp, Math.floor(now / 1000) + 12 * 3600);
});

test("VAPID settings are checked, so half-set or wrong keys mean alerts are simply off", () => {
  const { env } = vapidKeys();
  assert.ok(vapidFrom(env));
  assert.equal(vapidFrom({}), null);
  assert.equal(vapidFrom({ ...env, VAPID_SUBJECT: "" }), null);
  assert.equal(vapidFrom({ ...env, VAPID_SUBJECT: "http://example.com" }), null);
  assert.equal(vapidFrom({ ...env, VAPID_PRIVATE_KEY: "abc" }), null);
  assert.equal(vapidFrom({ ...env, VAPID_PUBLIC_KEY: env.VAPID_PUBLIC_KEY.slice(0, 40) }), null);
});

test("messages only ever go to a real browser push service, over https", () => {
  for (const ok of [
    "https://fcm.googleapis.com/fcm/send/abc:DEF_123",
    "https://updates.push.services.mozilla.com/wpush/v2/gAAAA",
    "https://web.push.apple.com/QGxx",
    "https://wns2-bl2p.notify.windows.com/w/?token=AQ",
  ]) assert.equal(pushEndpointOk(ok), true, ok);
  for (const bad of [
    "http://fcm.googleapis.com/fcm/send/abc",
    "https://fcm.googleapis.com.evil.example/x",
    "https://evil.example/fcm.googleapis.com",
    "https://user:pw@fcm.googleapis.com/x",
    "https://fcm.googleapis.com:8443/x",
    "https://169.254.169.254/latest",
    "https://localhost/x",
    "https://notify.windows.com.evil.example/x",
    "https://fcm.googleapis.com/" + "a".repeat(1000),
    "javascript:alert(1)",
    "",
    42,
  ]) assert.equal(pushEndpointOk(bad), false, String(bad));
});

test("device keys must be a P-256 public key and a 16-byte secret", () => {
  const dev = device();
  assert.equal(deviceKeysOk(dev.p256dh, dev.auth), true);
  assert.equal(deviceKeysOk(dev.p256dh.slice(1), dev.auth), false);
  assert.equal(deviceKeysOk(dev.p256dh, toBase64url(crypto.randomBytes(8))), false);
  assert.equal(deviceKeysOk("not base64!", dev.auth), false);
  assert.equal(fromBase64url("a+b/"), null);
});

test("sending posts the encrypted body with the right headers and never follows a redirect", async () => {
  const { env } = vapidKeys();
  const dev = device();
  const calls = [];
  const fetchImpl = async (url, init) => { calls.push({ url, init }); return new Response(null, { status: 201 }); };
  const sub = { endpoint: "https://fcm.googleapis.com/fcm/send/x1", p256dh: dev.p256dh, auth: dev.auth };
  assert.equal(await sendPush(sub, { title: "Hi" }, vapidFrom(env), { fetchImpl }), 201);
  const { url, init } = calls[0];
  assert.equal(url, sub.endpoint);
  assert.equal(init.method, "POST");
  assert.equal(init.redirect, "manual");
  assert.equal(init.headers["Content-Encoding"], "aes128gcm");
  assert.equal(init.headers.TTL, "86400");
  assert.match(init.headers.Authorization, /^vapid t=/);
  assert.equal(JSON.parse(decrypt(init.body, dev).text).title, "Hi");
  // A bad address isn't even tried.
  assert.equal(await sendPush({ ...sub, endpoint: "https://evil.example/x" }, { title: "Hi" }, vapidFrom(env), { fetchImpl }), 0);
  assert.equal(calls.length, 1);
});
