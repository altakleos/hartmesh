export function AttachmentName({ name }: { name: string }) {
  const letters = Array.from(
    new Intl.Segmenter(undefined, { granularity: "grapheme" }).segment(name),
    (part) => part.segment,
  );
  if (letters.length <= 6)
    return (
      <span className="block truncate" title={name}>
        {name}
      </span>
    );
  const length = Math.min(13, letters.length - 3);
  return (
    <span title={name} className="flex min-w-0 whitespace-nowrap">
      <span className="truncate">{letters.slice(0, -length).join("")}</span>
      <span className="-m-0.5 flex max-w-[calc(100%-0.25rem)] shrink-0 justify-end overflow-hidden p-0.5">
        <span className="shrink-0">{letters.slice(-length).join("")}</span>
      </span>
    </span>
  );
}
