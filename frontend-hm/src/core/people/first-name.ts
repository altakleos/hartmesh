const LATIN = /^[\p{Script=Latin}\p{Mark}\s.'’-]+$/u;

/** What to call somebody the second time: the first word of a Latin name, and any other name whole. */
export function firstName(name: string): string {
  const whole = name.trim();
  return LATIN.test(whole) ? whole.split(/\s+/)[0]! : whole;
}
