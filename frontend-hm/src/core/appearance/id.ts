export function validId(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^[a-z0-9][a-z0-9-]{0,39}$/.test(value) &&
    value !== "default" &&
    value !== "fonts"
  );
}
