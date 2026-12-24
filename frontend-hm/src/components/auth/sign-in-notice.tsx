import { TriangleAlert } from "lucide-react";

import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function SignInNotice({
  message,
  refusal = true,
}: {
  message: [string, string];
  /** Otherwise it tells of something that happened, and nobody was turned away. */
  refusal?: boolean;
}) {
  const { locale } = useI18n();
  return (
    <div
      role="alert"
      className={cn(
        "flex gap-3 rounded-xl px-3.5 py-3 text-[15px] leading-[1.4]",
        refusal ? "bg-bad-bg" : "bg-warn-bg",
      )}
    >
      <TriangleAlert
        className={cn(
          "mt-0.5 size-4 shrink-0",
          refusal ? "text-bad" : "text-warn",
        )}
        aria-hidden="true"
      />
      <p>
        <strong>{message[0]}</strong>
        {locale === "zh-CN" ? "" : " "}
        {message[1]}
      </p>
    </div>
  );
}
