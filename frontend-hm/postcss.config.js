import { fileURLToPath } from "node:url";

// A full path: Turbopack resolves plugin names from inside `.next`.
const dropColorMixFallbacks = fileURLToPath(
  new URL("./scripts/postcss-drop-color-mix-fallbacks.cjs", import.meta.url),
);

export default {
  plugins: {
    "@tailwindcss/postcss": {},
    [dropColorMixFallbacks]: {},
  },
};
