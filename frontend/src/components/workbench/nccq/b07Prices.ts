// Use strings throughout. Even integral VND can exceed Number.MAX_SAFE_INTEGER.
export function integerVnd(text: string): string | null {
  const parsed = /^(0|[1-9][0-9]{0,17}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,5})(?:,([0-9]{1,18}))?$/.exec(text.trim());
  if (!parsed) return null;
  const units = BigInt(parsed[1].replace(/\./g, "")) + ((parsed[2]?.[0] ?? "0") >= "5" ? 1n : 0n);
  return units > 0n && units < 10n ** 18n ? String(units) : null;
}

export function displayVnd(value: string) {
  return value.replace(/\B(?=(\d{3})+(?!\d))/g, ".");
}

export async function gridHash(scope: string[], prices: Record<string, string>) {
  const bytes = new TextEncoder().encode(JSON.stringify([...scope, Object.entries(prices).sort()]));
  const hash = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(hash), v => v.toString(16).padStart(2, "0")).join("");
}
