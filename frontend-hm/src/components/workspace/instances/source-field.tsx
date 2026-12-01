"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { WorkSource } from "@/core/agent-instances/api";
import { sharedSpaceOf } from "@/core/agent-instances/work-source";
import { useAuth } from "@/core/auth/AuthProvider";
import { readWorkspaceFolder } from "@/core/file-areas/workspace-folder";
import { useI18n } from "@/core/i18n/hooks";
import type { SharedFileInfo } from "@/core/shared/api";
import type { StorageSpace } from "@/core/spaces/api";

type Place = "" | "library" | "assignments" | "shared";

/** Chooses a file of the synth's library, of its assignments, or of Shared. */
export function SourceField({
  homeId,
  spaces,
  labels,
  onChange,
}: {
  homeId: string | null;
  spaces: readonly StorageSpace[];
  labels: { space: string; path: string };
  onChange: (source: WorkSource | null) => void;
}) {
  const { t } = useI18n();
  const [place, setPlace] = useState<Place>("");
  const [path, setPath] = useState("");
  const shared = sharedSpaceOf(spaces, homeId);
  const spaceId = place === "shared" ? shared : homeId;
  function choose(next: Place, file: string) {
    setPlace(next);
    setPath(file);
    const space_id = next === "shared" ? shared : homeId;
    onChange(
      next && space_id && file
        ? { kind: "space_file", space_id, path: `${next}/${file}` }
        : null,
    );
  }
  return (
    <div className="space-y-2">
      <label>
        {labels.space}
        <select
          value={place}
          onChange={(event) => choose(event.target.value as Place, "")}
        >
          <option value="">—</option>
          {homeId && (
            <>
              <option value="library">{t.synths.library.switch}</option>
              <option value="assignments">{t.agentWork.title}</option>
            </>
          )}
          {shared && <option value="shared">{t.shared.title}</option>}
        </select>
      </label>
      {place === "shared" && spaceId && (
        <SharedFolder pick={(file) => choose("shared", file)} />
      )}
      {place !== "" && place !== "shared" && (
        <label>
          {labels.path}
          <Input
            maxLength={1024}
            value={path}
            onChange={(event) => choose(place, event.target.value)}
          />
        </label>
      )}
      {place === "shared" && path && (
        <p role="status" className="break-all">
          {path}
        </p>
      )}
    </div>
  );
}

function SharedFolder({ pick }: { pick: (path: string) => void }) {
  const { user } = useAuth();
  const { t } = useI18n();
  const [folder, setFolder] = useState("");
  const list = useQuery({
    queryKey: [
      "work-source-shared",
      user?.id,
      user?.system_role,
      user?.permissions,
      folder,
    ],
    queryFn: ({ signal }) =>
      readWorkspaceFolder<SharedFileInfo>("shared", folder, signal),
    retry: false,
    gcTime: 0,
  });
  if (list.isPending) return <p role="status">{t.common.loading}</p>;
  if (list.isError)
    return (
      <div role="alert">
        <p>{t.agentInstances.operationError}</p>
        <Button
          type="button"
          variant="outline"
          onClick={() => void list.refetch()}
        >
          {t.agentInstances.refresh}
        </Button>
      </div>
    );
  return (
    <div className="space-y-1">
      {folder && (
        <Button
          type="button"
          variant="ghost"
          onClick={() =>
            setFolder(folder.slice(0, Math.max(0, folder.lastIndexOf("/"))))
          }
        >
          {t.storageSpaces.back}
        </Button>
      )}
      <ul>
        {list.data.directories?.map((row) => (
          <li key={row.path}>
            <Button
              type="button"
              variant="ghost"
              onClick={() => setFolder(row.path)}
            >
              {row.name}/
            </Button>
          </li>
        ))}
        {list.data.files.map((row) => (
          <li key={row.path}>
            <Button
              type="button"
              variant="ghost"
              onClick={() => pick(row.path)}
            >
              {row.name}
            </Button>
          </li>
        ))}
      </ul>
      {!list.data.count && <p>{t.storageSpaces.empty}</p>}
      {list.data.truncated && <p>{t.storageSpaces.truncated}</p>}
    </div>
  );
}
