/**
 * WCAG 2.1/2.2 relative luminance contrast calculator and Anti-Slop copy auditor.
 */

export function hexToRelativeLuminance(hex: string): number {
  const clean = hex.replace(/^#/, '');
  if (!/^[0-9a-fA-F]{6}$/.test(clean)) {
    throw new Error(`Invalid 6-digit hex color: ${hex}`);
  }
  const r = Number.parseInt(clean.slice(0, 2), 16) / 255;
  const g = Number.parseInt(clean.slice(2, 4), 16) / 255;
  const b = Number.parseInt(clean.slice(4, 6), 16) / 255;

  const toLinear = (c: number) =>
    c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);

  return 0.2126 * toLinear(r) + 0.7152 * toLinear(g) + 0.0722 * toLinear(b);
}

export function wcagContrastRatio(fgHex: string, bgHex: string): number {
  const l1 = hexToRelativeLuminance(fgHex);
  const l2 = hexToRelativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

export interface CopyAuditViolation {
  keyPath: string;
  reason: string;
  snippet: string;
}

export function auditUiCopyDictionary(
  obj: unknown,
  prefix: string = '',
): CopyAuditViolation[] {
  const violations: CopyAuditViolation[] = [];
  if (typeof obj === 'string') {
    if (obj.indexOf(String.fromCharCode(0x2014)) !== -1) {
      violations.push({
        keyPath: prefix,
        reason: 'Contains forbidden em-dash character',
        snippet: obj,
      });
    }
    return violations;
  }
  if (Array.isArray(obj)) {
    obj.forEach((item, idx) => {
      violations.push(...auditUiCopyDictionary(item, `${prefix}[${idx}]`));
    });
    return violations;
  }
  if (typeof obj === 'object' && obj !== null) {
    for (const [k, v] of Object.entries(obj)) {
      const nextPath = prefix ? `${prefix}.${k}` : k;
      violations.push(...auditUiCopyDictionary(v, nextPath));
    }
  }
  return violations;
}
