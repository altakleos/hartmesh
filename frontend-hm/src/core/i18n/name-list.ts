const HAN = /\p{Script=Han}/u;

/**
 * Names in the reader's language. In Chinese a name in Latin letters gets a
 * space beside the word that joins the last two, which `Intl` leaves out.
 */
export function nameList(
  names: string[],
  locale: string,
  type: "conjunction" | "disjunction" = "conjunction",
): string {
  const parts = new Intl.ListFormat(locale, { type }).formatToParts(names);
  if (!locale.startsWith("zh")) return parts.map(({ value }) => value).join("");
  return parts
    .map(({ type: kind, value }, at) => {
      if (kind !== "literal" || !HAN.test(value)) return value;
      const before = parts[at - 1]?.value.at(-1) ?? "";
      const after = parts[at + 1]?.value[0] ?? "";
      return `${HAN.test(before) ? "" : " "}${value}${HAN.test(after) ? "" : " "}`;
    })
    .join("");
}
