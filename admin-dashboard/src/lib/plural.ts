/**
 * Locale-aware count formatting using Intl.PluralRules instead of ad-hoc
 * singular/plural checks. Falls back to the "other" form when needed.
 */
export function formatCount(
  locale: string,
  count: number,
  forms: Partial<Record<Intl.LDMLPluralRule, string>> & { other: string }
): string {
  const rule = new Intl.PluralRules(locale).select(count);
  const noun = forms[rule] ?? forms.other;
  const number = new Intl.NumberFormat(locale).format(count);
  return `${number} ${noun}`;
}
