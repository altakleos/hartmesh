import { StartPage } from "@/components/auth/start-page";
import { getServerSideUser } from "@/core/auth/server";

/** For newcomers, and for whoever needs a new password. */
export default async function Page() {
  const session = await getServerSideUser();
  const user = "user" in session ? session.user : null;
  return <StartPage signedIn={user && (user.name ?? user.email)} />;
}
