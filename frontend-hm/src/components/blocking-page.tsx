import type { ReactNode } from "react";

export function BlockingPage({
  heading,
  message,
  support,
  action,
}: {
  heading: string;
  message: string;
  support?: ReactNode;
  action: ReactNode;
}) {
  return (
    <section
      aria-labelledby="blocking-page-heading"
      className="bg-background text-foreground flex w-full flex-1 items-center justify-center p-6"
    >
      <div className="grid w-full max-w-sm justify-items-start gap-4">
        <h1
          id="blocking-page-heading"
          className="min-w-0 text-2xl font-semibold wrap-anywhere"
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
