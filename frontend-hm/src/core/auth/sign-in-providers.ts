export type SignInProvider = {
  id: string;
  display_name: string;
  type: string;
};

/** The installation's public sign-in choices, shared by sign-in and Account. */
export async function loadSignInProviders(): Promise<SignInProvider[]> {
  const response = await fetch("/api/v1/auth/providers");
  if (!response.ok) return [];
  const data: { providers?: SignInProvider[] } = await response.json();
  return Array.isArray(data.providers) ? data.providers : [];
}
