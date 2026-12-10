import { TriangleAlert } from "lucide-react";

export function SignInNotice({ message }: { message: [string, string] }) {
  return (
    <div
      role="alert"
      className="bg-bad-bg flex gap-3 rounded-xl px-3.5 py-3 text-[15px] leading-[1.4]"
    >
      <TriangleAlert
        className="text-bad mt-0.5 size-4 shrink-0"
        aria-hidden="true"
      />
      <p>
        <strong>{message[0]}</strong> {message[1]}
      </p>
    </div>
  );
}
