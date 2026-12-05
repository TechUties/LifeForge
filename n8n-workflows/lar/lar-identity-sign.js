// Code-node snippet. Signs iss=svc:n8n with Node crypto Ed25519.
// The key is $env.LAR_N8N_IDENTITY_KEY (base64 PKCS8 PEM), loaded from
// secrets/identity/n8n.env. There is no default namespace: set LAR_N8N_NS.
// Workflow edits stay on the gated commit path or the owner's n8n UI.

const crypto = require("crypto");

function canonical(value) {
  if (value === null || typeof value !== "object") {
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    return "[" + value.map(canonical).join(",") + "]";
  }
  const keys = Object.keys(value).sort();
  return "{" + keys.map((key) => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
}

const pemB64 = $env.LAR_N8N_IDENTITY_KEY;
const ns = $env.LAR_N8N_NS;
if (!pemB64 || !ns) {
  throw new Error("LAR_N8N_IDENTITY_KEY and LAR_N8N_NS are required");
}
const now = Math.floor(Date.now() / 1000);
const payload = {
  sub: "svc:n8n",
  ns: ns,
  joint: [],
  iss: "svc:n8n",
  aud: "lar_core",
  iat: now,
  exp: now + 30,
  jti: crypto.randomBytes(16).toString("hex"),
};
const raw = Buffer.from(canonical(payload));
const key = crypto.createPrivateKey(Buffer.from(pemB64, "base64").toString("utf8"));
const sig = crypto.sign(null, raw, key);
const token = "v1." + raw.toString("base64url") + "." + sig.toString("base64url");
return [{ json: { token } }];
