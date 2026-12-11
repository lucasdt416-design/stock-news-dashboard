// Makes the key pair that lets StockPulse send phone and browser alerts (VAPID, RFC 8292).
// Run once on your own computer:  node scripts/make_vapid_keys.mjs
// Then set the two values as Cloudflare Pages secrets (see docs/alerts-setup.md). Keep the private
// key secret; the public one is shown to browsers. Making a new pair turns off everyone's alerts.
import { generateKeyPairSync } from "node:crypto";

const { publicKey, privateKey } = generateKeyPairSync("ec", { namedCurve: "prime256v1" });
const pub = publicKey.export({ format: "jwk" });
const priv = privateKey.export({ format: "jwk" });
const raw = Buffer.concat([Buffer.from([4]), Buffer.from(pub.x, "base64url"), Buffer.from(pub.y, "base64url")]);

console.log(`VAPID_PUBLIC_KEY=${raw.toString("base64url")}`);
console.log(`VAPID_PRIVATE_KEY=${priv.d}`);
