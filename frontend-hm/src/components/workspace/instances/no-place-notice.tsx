import { StatusBlock } from "@/components/ui/status-block";

/** Why no further synth can be created, at the button that was pressed. */
export function NoPlaceNotice({
  id,
  sentences,
  className,
}: {
  id: string;
  sentences: string[];
  className?: string;
}) {
  return (
    <StatusBlock
      id={id}
      kind="incomplete"
      role="alert"
      className={className}
      title={sentences.map((sentence) => (
        <span key={sentence} className="block font-normal">
          {sentence}
        </span>
      ))}
    />
  );
}
