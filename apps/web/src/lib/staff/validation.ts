/** Client-side mirrors of server input rules, so staff see a plain message before saving. */

/** Whole number within [min, max], else the error text shown under the field. */
export function intFieldError(raw: string, min: number, max: number): string | null {
  const msg = `Enter a whole number from ${min} to ${max}`;
  if (!/^\d+$/.test(raw.trim())) return msg;
  const n = Number(raw);
  return n < min || n > max ? msg : null;
}

/** Server: tables label `^[A-Za-z0-9][A-Za-z0-9 _\-./#]{0,39}$`. */
export const TABLE_LABEL_MAX = 40;
export function tableLabelError(raw: string): string | null {
  const v = raw.trim();
  if (!v) return "Enter a label";
  if (v.length > TABLE_LABEL_MAX) return `Use at most ${TABLE_LABEL_MAX} characters`;
  if (!/^[A-Za-z0-9][A-Za-z0-9 _\-./#]*$/.test(v)) return "Use letters, numbers, spaces and - _ . / #, starting with a letter or number";
  return null;
}

/** Name length limits enforced by the server (menu, kitchen). */
export const NAME_MAX = { category: 120, item: 160, group: 120, option: 120, station: 100 } as const;

export function nameError(raw: string, max: number): string | null {
  const v = raw.trim();
  if (!v) return "Enter a name";
  if (v.length > max) return `Use at most ${max} characters (${v.length} now)`;
  return null;
}
