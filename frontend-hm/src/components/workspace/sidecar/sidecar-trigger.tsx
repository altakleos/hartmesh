"use client";

import { MessageSquareTextIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { useI18n } from "@/core/i18n/hooks";

import { Tooltip } from "../tooltip";

import { useMaybeSidecar } from "./context";

export function useSidecarAction() {
  const { t } = useI18n();
  const sidecar = useMaybeSidecar();
  const [isReconciling, setIsReconciling] = useState(false);

  if (!sidecar?.sidecarThreadId) {
    return null;
  }

  const label = sidecar.open ? t.sidecar.close : t.sidecar.open;

  const handleClick = async () => {
    if (sidecar.open) {
      sidecar.close();
      return;
    }
    // The cached id may point at a sidecar thread deleted elsewhere. Re-query
    // the backend before opening; if it's gone, the forced restore clears the
    // id and this trigger unmounts (self-heals) instead of opening a dead
    // thread (#3555).
    setIsReconciling(true);
    try {
      const restoredThreadId = await sidecar.restoreSidecarThread({
        force: true,
      });
      if (restoredThreadId) {
        sidecar.openSidecar();
      }
    } finally {
      setIsReconciling(false);
    }
  };

  return { label, isReconciling, handleClick, open: sidecar.open };
}

export function SidecarTrigger() {
  const action = useSidecarAction();
  if (!action) return null;
  const { label, isReconciling, handleClick, open } = action;
  return (
    <Tooltip content={label}>
      <Button
        aria-label={label}
        className="text-muted-foreground hover:text-foreground"
        data-testid="sidecar-header-trigger"
        disabled={isReconciling}
        size="icon"
        type="button"
        variant={open ? "secondary" : "ghost"}
        onClick={() => {
          void handleClick();
        }}
      >
        <MessageSquareTextIcon />
      </Button>
    </Tooltip>
  );
}
