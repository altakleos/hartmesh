/** A final object may end at EOF. Keep partial UTF-8 and JSON across chunks. */
export async function* readLines(response: Response): AsyncGenerator<unknown> {
  const reader = response.body?.getReader();
  if (!reader) throw new Error("Invalid response");
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let rest = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      rest += decoder.decode(value, { stream: !done });
      const lines = rest.split("\n");
      rest = lines.pop()!;
      if (done && rest) lines.push(rest);
      for (const line of lines) {
        try {
          yield JSON.parse(line) as unknown;
        } catch {
          // Do not include response text in an exception.
          throw new Error("Invalid response");
        }
      }
      if (done) return;
    }
  } finally {
    reader.releaseLock();
  }
}
