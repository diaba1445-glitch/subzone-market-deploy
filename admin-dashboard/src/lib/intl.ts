/** Locale used for Intl formatting; Arabic keeps Latin digits for mixed product/code UIs. */
export function getIntlLocale(lang: "ar" | "en"): string {
  return lang === "ar" ? "ar-EG-u-nu-latn" : "en-US";
}
