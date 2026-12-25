/** Put in front of a shared synth's instructions; the person may take it out again. */
export const ADDED_SENTENCE = {
  "en-US":
    "Keep to yourself what a person tells you about themselves or about a colleague, unless they would clearly expect you to pass it on.",
  "zh-CN":
    "别人告诉你的关于他们自己或某位同事的事情，不要告诉其他人，除非对方显然希望你转告。",
} as const;

/** The sentence these instructions begin with, in whichever language it was added. */
export function leadingSentence(instructions: string): string | null {
  return (
    Object.values(ADDED_SENTENCE).find((sentence) =>
      instructions.startsWith(sentence),
    ) ?? null
  );
}

/** The instructions without the sentence, wherever in them it stands. */
export function withoutSentence(instructions: string): string {
  let text = instructions;
  for (const sentence of Object.values(ADDED_SENTENCE)) {
    const at = text.indexOf(sentence);
    if (at < 0) continue;
    const before = text.slice(0, at);
    const after = text.slice(at + sentence.length);
    if (!before.trim()) text = after.trimStart();
    else if (!after.trim()) text = before.trimEnd();
    else text = before + (before.endsWith("\n") ? after.trimStart() : after);
  }
  return text;
}

/** The instructions with the sentence in front, and never with two of them. */
export function withSentence(
  instructions: string,
  locale: keyof typeof ADDED_SENTENCE,
): string {
  if (leadingSentence(instructions)) return instructions;
  return [ADDED_SENTENCE[locale], withoutSentence(instructions)]
    .filter(Boolean)
    .join("\n\n");
}
