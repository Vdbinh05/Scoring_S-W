/**
 * Single-active-destination navigation resolver (FE-006).
 * Guarantees at most ONE destination per navigation set has aria-current="page"
 * (e.g., on /writing/task2, ONLY /writing/task2 is current, never parent /writing).
 */
export function resolveActiveNavHref(
  pathname: string | null | undefined,
  hrefs: readonly string[],
): string | null {
  const raw = (pathname ?? '/').trim();
  const normalized = raw === '/' ? '/' : raw.replace(/\/+$/, '') || '/';

  for (const href of hrefs) {
    const normHref = href === '/' ? '/' : href.replace(/\/+$/, '') || '/';
    if (normalized === normHref) {
      return href;
    }
  }

  let bestMatch: string | null = null;
  let bestLen = -1;
  for (const href of hrefs) {
    const normHref = href === '/' ? '/' : href.replace(/\/+$/, '') || '/';
    if (normHref === '/') continue;
    if (normalized.startsWith(`${normHref}/`) && normHref.length > bestLen) {
      bestMatch = href;
      bestLen = normHref.length;
    }
  }

  return bestMatch;
}
