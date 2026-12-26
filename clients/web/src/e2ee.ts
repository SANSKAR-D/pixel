const E2E_PREFIX = "e2ee:v1:";

function b64UrlEncode(bytes: Uint8Array): string {
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_");
}

function b64UrlDecode(text: string): Uint8Array {
  const norm = text.replace(/-/g, "+").replace(/_/g, "/");
  const pad = "=".repeat((4 - (norm.length % 4)) % 4);
  const bin = atob(norm + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}

async function importAesKey(keyB64: string): Promise<CryptoKey> {
  if (!globalThis.crypto?.subtle) {
    throw new Error("E2E encryption requires HTTPS (Web Crypto is disabled on plain HTTP). Leave E2E Key blank or open over HTTPS.");
  }
  const raw = b64UrlDecode(keyB64.trim());
  const buf = raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer;
  return crypto.subtle.importKey("raw", buf, { name: "AES-GCM" }, false, [
    "encrypt",
    "decrypt",
  ]);
}

export async function encryptText(plaintext: string, keyB64: string): Promise<string> {
  if (!keyB64 || !plaintext) return plaintext;
  const key = await importAesKey(keyB64);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    new TextEncoder().encode(plaintext),
  );
  return `${E2E_PREFIX}${b64UrlEncode(iv)}:${b64UrlEncode(new Uint8Array(ct))}`;
}

export async function decryptText(payload: string, keyB64: string): Promise<string> {
  if (!keyB64 || !payload.startsWith(E2E_PREFIX)) return payload;
  const body = payload.slice(E2E_PREFIX.length);
  const idx = body.indexOf(":");
  if (idx < 0) return payload;
  const iv = b64UrlDecode(body.slice(0, idx));
  const ct = b64UrlDecode(body.slice(idx + 1));
  const ivBuf = iv.buffer.slice(iv.byteOffset, iv.byteOffset + iv.byteLength) as ArrayBuffer;
  const ctBuf = ct.buffer.slice(ct.byteOffset, ct.byteOffset + ct.byteLength) as ArrayBuffer;
  const key = await importAesKey(keyB64);
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv: ivBuf }, key, ctBuf);
  return new TextDecoder().decode(pt);
}
