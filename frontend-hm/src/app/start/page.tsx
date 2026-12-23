import { StartPage } from "@/components/auth/start-page";
import { getServerSideUser } from "@/core/auth/server";

/** Where a link to choose a password leads. */
export default async function Page() {
  const session = await getServerSideUser();
  const user = "user" in session ? session.user : null;
  return <StartPage signedIn={user && (user.name ?? user.email)} />;
}
