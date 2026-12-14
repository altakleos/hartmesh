const stateKey = "conversationFilePreview";

type PreviewEntry = {
  scope: string;
  artifact: string;
  opener: string;
};

export function currentFilePreview(scope: string | null): PreviewEntry | null {
  const entry = window.history.state?.[stateKey] as PreviewEntry | undefined;
  return scope && entry?.scope === scope ? entry : null;
}

export function recordFilePreview(
  scope: string,
  artifact: string,
  opener: string,
) {
  const current = currentFilePreview(scope);
  const state = {
    ...window.history.state,
    [stateKey]: { scope, artifact, opener: current?.opener ?? opener },
  };
  if (current) window.history.replaceState(state, "");
  else window.history.pushState(state, "");
}

export function forgetFilePreview(
  scope: string | null,
  { goBack = true } = {},
): boolean {
  if (!currentFilePreview(scope)) return false;
  const state = { ...window.history.state };
  delete state[stateKey];
  window.history.replaceState(state, "");
  if (goBack) window.history.back();
  return true;
}
