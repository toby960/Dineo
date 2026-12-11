/** Per-browser device key: lets the server recognise this phone when it scans the same table
 * twice (re-scan, double request), so it rejoins its own session instead of counting a new
 * device or being told the table is occupied. Random, never derived from the device. */

const KEY = "ss.device";
let memory: string | null = null;

/** 32 random bytes as unpadded base64url (43 characters). */
export function newDeviceKey(rand: (a: Uint8Array) => Uint8Array = (a) => crypto.getRandomValues(a)): string {
  const bytes = rand(new Uint8Array(32));
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

const VALID = /^[A-Za-z0-9_-]{43}$/;

export function deviceKey(): string {
  try {
    const stored = localStorage.getItem(KEY);
    if (stored && VALID.test(stored)) return stored;
    const fresh = newDeviceKey();
    localStorage.setItem(KEY, fresh);
    return fresh;
  } catch {
    // storage unavailable (private mode): keep one key for this page's lifetime
    memory ??= newDeviceKey();
    return memory;
  }
}
