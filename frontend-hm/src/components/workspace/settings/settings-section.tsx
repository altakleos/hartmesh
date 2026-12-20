import { cn } from "@/lib/utils";

export function SettingsSection({
  className,
  title,
  description,
  children,
}: {
  className?: string;
  title: React.ReactNode;
  description?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <section className={cn(className)}>
      {title !== null && (
        <header className="space-y-2">
          <div className="text-lg font-semibold">{title}</div>
          {description && (
            <div className="text-muted-foreground text-sm">{description}</div>
          )}
        </header>
      )}
      <div className={title === null ? undefined : "mt-4"}>{children}</div>
    </section>
  );
}
