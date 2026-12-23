/**
 * Set up for every DOM test: `findBy*` and `waitFor` return only once React's
 * pending passive effects have run.
 *
 * They resolve as soon as the document shows what was asked for. React commits
 * that document first and runs the passive effects in a later task of its
 * scheduler, so a test that then looks for what an effect does (moving the
 * focus, say) passes or fails with the load on the machine.
 *
 * An empty `act` does not run them: they were scheduled outside `act` and are
 * not in its queue. A synchronous render does, because React runs whatever
 * passive effects are pending before it renders anything else, on any root.
 * No timer is involved, so fake timers cannot hold this up.
 */
import { configure, getConfig } from "@testing-library/react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";

const spare = createRoot(document.createElement("div"));

const actEnvironment = globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean };

function runPendingEffects() {
  // The effects were scheduled outside `act`. Running them as if inside a test
  // environment would have React warn about every state they set.
  const previous = actEnvironment.IS_REACT_ACT_ENVIRONMENT;
  actEnvironment.IS_REACT_ACT_ENVIRONMENT = false;
  try {
    flushSync(() => spare.render(null));
  } finally {
    actEnvironment.IS_REACT_ACT_ENVIRONMENT = previous;
  }
}

// `configure` makes a new object, so this one keeps the wrapper replaced below.
const library = getConfig();

configure({
  asyncWrapper: async (callback) => {
    const result = await library.asyncWrapper(callback);
    runPendingEffects();
    return result;
  },
});
