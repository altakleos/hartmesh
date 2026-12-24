const HERE = "\u0000";

/**
 * A sentence with a name that starts a new line rather than break, and breaks
 * only where a line of its own is too narrow. Marks at the name stay with it.
 */
export function WholeName({
  name,
  text,
}: {
  name: string;
  text: (name: string) => string;
}) {
  const [before = "", after = ""] = text(HERE).split(HERE);
  const opening = /\p{P}*$/u.exec(before)![0];
  const closing = /^\p{P}*/u.exec(after)![0];
  return (
    <>
      {before.slice(0, before.length - opening.length)}
      <span className="inline-block max-w-full [overflow-wrap:anywhere]">
        {opening + name + closing}
      </span>
      {after.slice(closing.length)}
    </>
  );
}
