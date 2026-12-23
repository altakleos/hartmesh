import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { Button } from "@/components/ui/button";
import { StatusBlock } from "@/components/ui/status-block";
import { useAuth } from "@/core/auth/AuthProvider";
import {
  confirmReturnedWork,
  readReturnedWork,
  type ReturnedWork,
} from "@/core/people/returned-work";
import { channelSourceForProvider } from "@/core/threads/utils";

import { TIGHT, usePeopleCopy } from "./settings/people/copy";

/** What was read in this tab, whether or not the Gateway heard of it. */
const seen = new Set<string>();

/** Says once what works again after an account was turned on again. */
export function ReturnedWorkNotice({
  onQuiet,
}: {
  /** Whether it has nothing to say, which it does not know at first. */
  onQuiet: (quiet: boolean) => void;
}) {
  const { copy } = usePeopleCopy();
  const { user } = useAuth();
  const client = useQueryClient();
  const queryKey = ["returned-work", user?.id];
  const { data, isPending } = useQuery({
    queryKey,
    queryFn: ({ signal }) => readReturnedWork(signal),
    staleTime: Infinity,
  });
  const things =
    data &&
    [
      data.schedules && copy.returned.schedules(data.schedules),
      ...data.apps.map((id) => {
        const label = channelSourceForProvider(id)?.label;
        // An app without a name of its own here only repeats its id.
        return label !== id && label;
      }),
      data.connections && copy.returned.connections(data.connections),
    ].filter((thing) => typeof thing === "string");
  const speaks = !!data && !!things?.length && !seen.has(data.id);
  const quiet = !isPending && !speaks;
  useEffect(() => {
    onQuiet(quiet);
    return () => onQuiet(false);
  }, [onQuiet, quiet]);
  if (!data || !things || !speaks) return null;

  const confirm = ({ id }: ReturnedWork) => {
    seen.add(id);
    client.setQueryData(queryKey, null);
    document
      .getElementById("workspace-content")
      ?.focus({ preventScroll: true });
    void confirmReturnedWork(id).then((next) => {
      if (next) client.setQueryData(queryKey, next);
      void client.invalidateQueries({ queryKey: ["features"] });
    });
  };
  return (
    <StatusBlock
      kind="kept"
      role="status"
      className={`${TIGHT} bg-accent text-foreground m-4 [overflow-wrap:anywhere]`}
      title={copy.returned.title}
      action={
        <Button variant="outline" onClick={() => confirm(data)}>
          {copy.returned.ok}
        </Button>
      }
    >
      <p>{copy.returned.work(things)}</p>
    </StatusBlock>
  );
}
