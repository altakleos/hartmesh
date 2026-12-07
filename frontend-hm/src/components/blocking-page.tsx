import type { ReactNode } from "react";

export function BlockingPage({
  heading,
  id,
  eyebrow,
  message,
  support,
  action,
}: {
  heading: string;
  id?: string;
  eyebrow?: string;
  message: string;
  support?: ReactNode;
  action: ReactNode;
}) {
  return (
    <section
      id={id}
      tabIndex={id ? -1 : undefined}
      aria-labelledby="blocking-page-heading"
      className="bg-background text-foreground flex w-full flex-1 items-center justify-center p-6"
    >
      <div className="grid w-full max-w-[472px] justify-items-start gap-4">
        {eyebrow && (
          <div className="font-serif text-lg font-semibold">{eyebrow}</div>
        )}
        <h1
          id="blocking-page-heading"
          className="min-w-0 text-xl font-semibold wrap-anywhere"
        >
          {heading}
        </h1>
        <p>{message}</p>
        {support}
        {action}
      </div>
    </section>
  );
}
