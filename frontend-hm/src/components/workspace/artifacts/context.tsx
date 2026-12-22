import { usePathname } from "next/navigation";
import {
  createContext,
  type Dispatch,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
  type SetStateAction,
} from "react";
import type { StickToBottomContext } from "use-stick-to-bottom";

import { useSidebar } from "@/components/ui/sidebar";
import type { ArtifactDraftState } from "@/core/artifacts/editing";
import {
  applyArtifactSelectionDraft,
  type ArtifactSelectionEdit,
} from "@/core/artifacts/selection";
import { useAuth } from "@/core/auth/AuthProvider";
import { env } from "@/env";

import {
  captureFileCardPosition,
  type FileCardPosition,
} from "./file-card-position";
import {
  currentFilePreview,
  forgetFilePreview,
  recordFilePreview,
} from "./file-preview-history";

type ArtifactDrafts = Record<string, ArtifactDraftState>;

export interface ArtifactsContextType {
  artifacts: string[];
  setArtifacts: (artifacts: string[]) => void;

  selectedArtifact: string | null;
  autoSelect: boolean;
  select: (artifact: string, autoSelect?: boolean) => void;
  deselect: () => void;

  open: boolean;
  autoOpen: boolean;
  setOpen: (open: boolean) => void;
  /** The write preview that opened by itself and is still the person's view. */
  autoOpenedArtifact: string | null;
  /**
   * Leave the automatic preview of a write that was dropped. A panel the person
   * had open goes back to its files. Later writes still open by themselves.
   */
  leaveDroppedPreview: () => { closed: boolean; returnFocus: Element | null };
  /** Retire the preview and report whether navigation can replace its step. */
  closeForNavigation: () => boolean;
  openPreviewFrom: (
    artifact: string,
    trigger: HTMLElement,
    activation?: "keyboard" | "pointer",
    scroll?: StickToBottomContext,
  ) => void;
  takeFileCardPosition: () => FileCardPosition | null;
  dockedFocusRequest: { artifact: string } | null;
  focusDockedPreview: (button: HTMLButtonElement) => void;
  restorePreviewFocus: () => void;

  drafts: ArtifactDrafts;
  setDrafts: Dispatch<SetStateAction<ArtifactDrafts>>;
  applySelectionDraft: (
    edit: ArtifactSelectionEdit,
    replacement: string,
  ) => boolean;
  editingPath: string | null;
  setEditingPath: Dispatch<SetStateAction<string | null>>;
}

const ArtifactsContext = createContext<ArtifactsContextType | undefined>(
  undefined,
);

// v1 entries did not record an owner and must never be restored.
const ARTIFACTS_STORAGE_PREFIX = "deerflow:artifacts:v2";

type PersistedArtifactsState = {
  artifacts: string[];
  selectedArtifact: string | null;
  open: boolean;
};

function storageKey(userId: string, pathname: string) {
  return `${ARTIFACTS_STORAGE_PREFIX}:${encodeURIComponent(userId)}:${encodeURIComponent(pathname)}`;
}

function readPersistedState(key: string): PersistedArtifactsState | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<PersistedArtifactsState>;
    if (
      !Array.isArray(parsed.artifacts) ||
      !parsed.artifacts.every((artifact) => typeof artifact === "string") ||
      !(
        parsed.selectedArtifact === null ||
        typeof parsed.selectedArtifact === "string"
      ) ||
      typeof parsed.open !== "boolean"
    ) {
      return null;
    }
    return {
      artifacts: parsed.artifacts,
      selectedArtifact: parsed.selectedArtifact,
      open: parsed.open,
    };
  } catch {
    return null;
  }
}

interface ArtifactsProviderProps {
  children: ReactNode;
}

export function ArtifactsProvider({ children }: ArtifactsProviderProps) {
  const { user } = useAuth();
  const [artifacts, setArtifacts] = useState<string[]>([]);
  const [selectedArtifact, setSelectedArtifact] = useState<string | null>(null);
  const [autoSelect, setAutoSelect] = useState(true);
  const [open, setOpen] = useState(
    env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true",
  );
  const [autoOpen, setAutoOpen] = useState(true);
  const [autoPreview, setAutoPreview] = useState<{
    artifact: string;
    openedPanel: boolean;
    returnFocus: Element | null;
  } | null>(null);
  // Draft actions can arrive together before the next render. Apply and report
  // their outcomes against the latest accepted draft, in arrival order.
  const currentDrafts = useRef<ArtifactDrafts>({});
  const [drafts, renderDrafts] = useState(currentDrafts.current);
  const setDrafts = useCallback((change: SetStateAction<ArtifactDrafts>) => {
    const next =
      typeof change === "function" ? change(currentDrafts.current) : change;
    currentDrafts.current = next;
    renderDrafts(next);
  }, []);
  const applySelectionDraft = useCallback(
    (edit: ArtifactSelectionEdit, replacement: string) => {
      const next = applyArtifactSelectionDraft(
        currentDrafts.current[edit.filepath],
        edit,
        replacement,
      );
      if (!next) return false;
      setDrafts({ ...currentDrafts.current, [edit.filepath]: next });
      return true;
    },
    [setDrafts],
  );
  const [editingPath, setEditingPath] = useState<string | null>(null);
  const { setOpen: setSidebarOpen } = useSidebar();
  const pathname = usePathname();
  const key = user && pathname ? storageKey(user.id, pathname) : null;
  const hydratedKeyRef = useRef<string | null>(null);
  const fileHistoryActive = useRef(false);
  const previewTrigger = useRef<{
    artifact: string;
    element: HTMLElement | null;
    preserveScroll?: boolean;
  } | null>(null);
  const [dockedFocusRequest, setDockedFocusRequest] = useState<{
    artifact: string;
  } | null>(null);

  useEffect(() => {
    previewTrigger.current = null;
    setDockedFocusRequest(null);
    setAutoPreview(null);
    const persisted = key ? readPersistedState(key) : null;
    const entry = currentFilePreview(key);
    fileHistoryActive.current = !!entry;
    const selected = entry?.artifact ?? persisted?.selectedArtifact ?? null;
    if (entry) {
      previewTrigger.current = {
        artifact: entry.opener,
        element: null,
        preserveScroll: true,
      };
    }
    setArtifacts(persisted?.artifacts ?? []);
    setSelectedArtifact(selected);
    setOpen(
      entry
        ? true
        : (persisted?.open ?? env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true"),
    );
    setAutoOpen(!entry);
    setAutoSelect(!selected);
    setDrafts({});
    setEditingPath(null);
    hydratedKeyRef.current = key;
  }, [key, setDrafts]);

  useEffect(() => {
    const hasUnsavedDrafts = Object.values(drafts).some(
      (draft) => draft.draftContent !== draft.baselineContent,
    );
    if (!hasUnsavedDrafts) {
      return;
    }
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [drafts]);

  useEffect(() => {
    if (!key || hydratedKeyRef.current !== key) {
      return;
    }
    try {
      window.sessionStorage.setItem(
        key,
        JSON.stringify({ artifacts, selectedArtifact, open }),
      );
    } catch {
      // Browser storage can be disabled or full; panel state must keep working.
    }
  }, [artifacts, open, key, selectedArtifact]);

  useEffect(() => {
    const onPopState = () => {
      if (window.location.pathname !== pathname) return;
      const entry = currentFilePreview(key);
      if (entry) {
        setAutoPreview(null);
        if (previewTrigger.current?.artifact !== entry.opener) {
          previewTrigger.current = {
            artifact: entry.opener,
            element: null,
            preserveScroll: true,
          };
        }
        setSelectedArtifact(entry.artifact);
        setAutoOpen(false);
        setAutoSelect(false);
        setOpen(true);
      } else if (fileHistoryActive.current) {
        setDockedFocusRequest(null);
        setAutoOpen(false);
        setAutoSelect(false);
        setOpen(false);
      }
      fileHistoryActive.current = !!entry;
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [key, pathname]);

  const closeFileHistory = useCallback(
    (options?: { goBack?: boolean }) => {
      fileHistoryActive.current = false;
      return forgetFilePreview(key, options);
    },
    [key],
  );

  const select = useCallback(
    (artifact: string, autoSelect = false) => {
      setSelectedArtifact(artifact);
      const narrow = window.matchMedia("(width < 1280px)").matches;
      const returnedFile = !artifact.startsWith("write-file:");
      const entry = currentFilePreview(key);
      if (!autoSelect && entry && key) {
        if (narrow && returnedFile)
          recordFilePreview(key, artifact, entry.opener);
        else closeFileHistory();
      }
      if (
        env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY !== "true" &&
        (!returnedFile || narrow)
      ) {
        setSidebarOpen(false);
      }
      if (autoSelect) {
        const returnFocus = document.activeElement;
        setAutoPreview((current) =>
          current
            ? { ...current, artifact }
            : { artifact, openedPanel: !open, returnFocus },
        );
      } else {
        setAutoPreview(null);
        setAutoSelect(false);
      }
    },
    [closeFileHistory, key, open, setSidebarOpen],
  );

  const fileCardPosition = useRef<FileCardPosition | null>(null);
  const takeFileCardPosition = useCallback(() => {
    const position = fileCardPosition.current;
    fileCardPosition.current = null;
    return position;
  }, []);

  const openPreviewFrom = useCallback(
    (
      artifact: string,
      trigger: HTMLElement,
      activation?: "keyboard" | "pointer",
      scroll?: StickToBottomContext,
    ) => {
      const track =
        !!key &&
        !artifact.startsWith("write-file:") &&
        window.matchMedia("(width < 1280px)").matches;
      if (!track || !currentFilePreview(key)) {
        previewTrigger.current = {
          artifact,
          element: trigger,
          preserveScroll: track,
        };
      }
      const docked =
        activation !== undefined &&
        !artifact.startsWith("write-file:") &&
        window.matchMedia("(width >= 1280px)").matches;
      fileCardPosition.current =
        docked &&
        scroll &&
        (!open || selectedArtifact?.startsWith("write-file:"))
          ? captureFileCardPosition(trigger, scroll)
          : null;
      if (!docked) trigger.focus({ preventScroll: true });
      setDockedFocusRequest(
        docked && activation === "keyboard" ? { artifact } : null,
      );
      if (track && !currentFilePreview(key)) {
        recordFilePreview(key, artifact, artifact);
        fileHistoryActive.current = true;
      }
      select(artifact);
      setOpen(true);
    },
    [key, open, select, selectedArtifact],
  );

  const focusDockedPreview = useCallback((button: HTMLButtonElement) => {
    button.focus({ preventScroll: true });
    setDockedFocusRequest(null);
  }, []);

  const restorePreviewFocus = useCallback(() => {
    const opener = previewTrigger.current;
    if (!opener) return;
    // A responsive layout can replace the opener while the file is open.
    const trigger = opener.element?.isConnected
      ? opener.element
      : Array.from(
          document.querySelectorAll<HTMLButtonElement>(
            '[data-slot="artifact-preview-trigger"]',
          ),
        ).find((button) => button.dataset.artifactPath === opener.artifact);
    if (!trigger || trigger.closest('[aria-hidden="true"], [inert]')) return;
    trigger.focus({ preventScroll: opener.preserveScroll });
    if (document.activeElement === trigger) previewTrigger.current = null;
  }, []);
  useEffect(() => {
    if (!open) restorePreviewFocus();
  }, [open, restorePreviewFocus]);

  const deselect = useCallback(() => {
    closeFileHistory();
    setDockedFocusRequest(null);
    setSelectedArtifact(null);
    setAutoPreview(null);
    setAutoSelect(true);
    setOpen(false);
  }, [closeFileHistory]);

  const leaveDroppedPreview = () => {
    const closed = autoPreview?.openedPanel ?? false;
    setAutoPreview(null);
    if (closed) setOpen(false);
    else setSelectedArtifact(null);
    return { closed, returnFocus: autoPreview?.returnFocus ?? null };
  };

  const closePreview = () => {
    setDockedFocusRequest(null);
    setAutoPreview(null);
    if (autoOpen) {
      setAutoOpen(false);
      setAutoSelect(false);
    }
    setOpen(false);
  };

  const value: ArtifactsContextType = {
    artifacts,
    setArtifacts,

    open,
    autoOpen,
    autoSelect,
    openPreviewFrom,
    takeFileCardPosition,
    dockedFocusRequest,
    focusDockedPreview,
    restorePreviewFocus,
    autoOpenedArtifact: autoPreview?.artifact ?? null,
    leaveDroppedPreview,
    setOpen: (isOpen: boolean) => {
      if (isOpen) {
        setOpen(true);
        return;
      }
      closeFileHistory();
      closePreview();
    },
    closeForNavigation: () => {
      const replaceEntry = closeFileHistory({ goBack: false });
      closePreview();
      return replaceEntry;
    },

    selectedArtifact,
    select,
    deselect,

    drafts,
    setDrafts,
    applySelectionDraft,
    editingPath,
    setEditingPath,
  };

  return (
    <ArtifactsContext.Provider value={value}>
      {children}
    </ArtifactsContext.Provider>
  );
}

export function useArtifacts() {
  const context = useContext(ArtifactsContext);
  if (context === undefined) {
    throw new Error("useArtifacts must be used within an ArtifactsProvider");
  }
  return context;
}
