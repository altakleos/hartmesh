import { FilesIcon, XIcon } from "lucide-react";
import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import {
  type Layout,
  type PanelSize,
  usePanelRef,
} from "react-resizable-panels";

import { ConversationEmptyState } from "@/components/ai-elements/conversation";
import { Button } from "@/components/ui/button";
import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
} from "@/components/ui/resizable";
import { ScrollArea } from "@/components/ui/scroll-area";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { isDroppedWriteFileArtifact } from "@/core/artifacts/preview";
import { useI18n } from "@/core/i18n/hooks";
import { env } from "@/env";
import { useIsMobile } from "@/hooks/use-mobile";
import { cn } from "@/lib/utils";

import { useArtifacts } from "../artifacts/context";
import { keepFileCardPosition } from "../artifacts/file-card-position";
import { useMaybeBrowserView } from "../browser-view/context";
import { useThread } from "../messages/context";
import { useMaybeSidecar } from "../sidecar/context";
import { findWorkspaceMessageBox } from "../workspace-skip-link";

import { useConversationFiles } from "./conversation-files";

function RightPanelLoading() {
  return (
    <div className="grid size-full place-items-center">
      <p role="status" className="text-muted-foreground text-sm">
        Loading panel…
      </p>
    </div>
  );
}

const ArtifactFileDetail = dynamic(
  () =>
    import("../artifacts/artifact-file-detail").then(
      (module) => module.ArtifactFileDetail,
    ),
  { loading: RightPanelLoading },
);
const ArtifactFileList = dynamic(
  () =>
    import("../artifacts/artifact-file-list").then(
      (module) => module.ArtifactFileList,
    ),
  { loading: RightPanelLoading },
);
const BrowserViewPanel = dynamic(
  () =>
    import("../browser-view/browser-view-panel").then(
      (module) => module.BrowserViewPanel,
    ),
  { loading: RightPanelLoading },
);
const SidecarPanel = dynamic(
  () =>
    import("../sidecar/sidecar-panel").then((module) => module.SidecarPanel),
  { loading: RightPanelLoading },
);

const RIGHT_PANEL_ANIMATION_MS = 280;
const RIGHT_PANEL_DEFAULT_SIZE = "40%";

/** The interruption explains the closed panel; without one, go on writing. */
function focusAfterDroppedWrite(artifact: string, returnFocus: Element | null) {
  const messageId = new URL(artifact).searchParams.get("message_id");
  const notice = Array.from(
    document.querySelectorAll<HTMLElement>("[data-interrupted-reply]"),
  ).find((element) => element.dataset.interruptedReply === messageId);
  for (const target of [
    notice,
    returnFocus,
    findWorkspaceMessageBox(document.body),
  ]) {
    if (!(target instanceof HTMLElement) || target === document.body) continue;
    target.focus();
    if (document.activeElement === target) return;
  }
}

type RightPanelKind = "sidecar" | "artifacts" | "browser";

const ChatBox: React.FC<{
  children: React.ReactNode;
  threadId: string;
  browserEnabled?: boolean;
  initialNewChat?: boolean;
}> = ({
  children,
  threadId,
  browserEnabled = true,
  initialNewChat = false,
}) => {
  const { thread } = useThread();
  const conversation = useConversationFiles();
  const artifactsEnabled = !conversation.agent && !conversation.locked;
  const isMobile = useIsMobile();
  const isNarrowFileViewport = useIsMobile(1280);
  const { t } = useI18n();
  const pathname = usePathname();
  const threadIdRef = useRef(threadId);

  const {
    artifacts,
    restorePreviewFocus,
    takeFileCardPosition,
    open: artifactsOpen,
    setOpen: setArtifactsOpen,
    setArtifacts,
    select: selectArtifact,
    deselect,
    selectedArtifact,
    autoOpenedArtifact,
    leaveDroppedPreview,
  } = useArtifacts();
  const sidecar = useMaybeSidecar();
  const sidecarOpen = sidecar?.open ?? false;
  const browserView = useMaybeBrowserView();
  const browserViewOpen = browserEnabled && (browserView?.open ?? false);

  const [autoSelectFirstArtifact, setAutoSelectFirstArtifact] = useState(true);
  useEffect(() => {
    const threadArtifacts = Array.isArray(thread.values.artifacts)
      ? thread.values.artifacts
      : undefined;

    if (threadIdRef.current !== threadId) {
      threadIdRef.current = threadId;
      deselect();
    }

    // Update artifacts from the current thread
    // An empty initial state must not erase artifacts restored by the provider
    // before the persisted thread state has arrived.
    if (threadArtifacts && threadArtifacts.length > 0) {
      setArtifacts(threadArtifacts);
    }

    // DO NOT automatically deselect the artifact when switching threads, because the artifacts auto discovering is not work now.
    // if (
    //   selectedArtifact &&
    //   !thread.values.artifacts?.includes(selectedArtifact)
    // ) {
    //   deselect();
    // }

    if (
      env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true" &&
      autoSelectFirstArtifact
    ) {
      if (threadArtifacts && threadArtifacts.length > 0) {
        setAutoSelectFirstArtifact(false);
        selectArtifact(threadArtifacts[0]!);
      }
    }
  }, [
    threadId,
    autoSelectFirstArtifact,
    deselect,
    selectArtifact,
    selectedArtifact,
    setArtifacts,
    thread.values.artifacts,
  ]);

  const artifactPanelOpen = useMemo(() => {
    if (!artifactsEnabled) return false;
    if (sidecarOpen) {
      return false;
    }
    if (env.NEXT_PUBLIC_STATIC_WEBSITE_ONLY === "true") {
      return artifactsOpen && artifacts?.length > 0;
    }
    return artifactsOpen;
  }, [artifactsEnabled, artifactsOpen, artifacts, sidecarOpen]);

  const returnedFileSelected =
    !!selectedArtifact && !selectedArtifact.startsWith("write-file:");
  const modalFileOpen =
    artifactPanelOpen && returnedFileSelected && isNarrowFileViewport;
  const dockedFile =
    artifactPanelOpen && returnedFileSelected && !isNarrowFileViewport;
  const activeRightPanel: RightPanelKind | null = sidecarOpen
    ? "sidecar"
    : browserViewOpen
      ? "browser"
      : artifactPanelOpen && !modalFileOpen
        ? "artifacts"
        : null;
  const rightPanelOpen = activeRightPanel !== null;
  const [renderedRightPanel, setRenderedRightPanel] =
    useState<RightPanelKind | null>(activeRightPanel);

  const resizableIdBase = useMemo(() => {
    return pathname.replace(/[^a-zA-Z0-9_-]+/g, "-").replace(/^-+|-+$/g, "");
  }, [pathname]);

  const sidePanelRef = usePanelRef();
  const groupElement = useRef<HTMLDivElement>(null);
  // Width the panel reopens at: the last size the user dragged it to.
  const openSizeRef = useRef(RIGHT_PANEL_DEFAULT_SIZE);
  // While the panel width animates, the content is held at its final width and
  // clipped instead of reflowing every frame — a reflowing message list keeps
  // re-running its scroll-to-bottom (pinned by the sidecar scroll regression
  // test), and re-wrapping text mid-animation looks unsettled. Expressed in
  // `cqw` against the group so it tracks the final width even if the group
  // itself resizes during the animation.
  const [pinnedContentWidth, setPinnedContentWidth] = useState<string | null>(
    null,
  );
  // Size transitions belong to open/close only: leaving them on during a drag
  // would interpolate every pointer frame and make the handle feel laggy.
  const [animatingRightPanel, setAnimatingRightPanel] = useState(false);
  const rightPanelOpenRef = useRef(rightPanelOpen);
  // Read once: `defaultSize` only applies on mount, the effect below owns every
  // later open/close.
  const [initialRightPanelSize] = useState(() =>
    rightPanelOpen ? (dockedFile ? "440px" : RIGHT_PANEL_DEFAULT_SIZE) : "0%",
  );

  const handleSidePanelResize = useCallback(
    (size: PanelSize) => {
      if (!rightPanelOpenRef.current || dockedFile || size.asPercentage <= 0) {
        return;
      }
      openSizeRef.current = `${size.asPercentage}%`;
    },
    [dockedFile],
  );

  const handlePanelGroupLayoutChanged = useCallback(
    (layout: Layout) => {
      if (
        dockedFile ||
        !rightPanelOpenRef.current ||
        layout[`${resizableIdBase}-side`] !== 0
      ) {
        return;
      }

      // Finalize a drag-collapse only after the pointer is released. Closing
      // from onResize at the first 0% frame would break a continuous gesture
      // that reaches the edge and then reverses before release.
      if (activeRightPanel === "sidecar") {
        sidecar?.close();
      } else if (activeRightPanel === "browser") {
        browserView?.close();
      } else if (activeRightPanel === "artifacts") {
        setArtifactsOpen(false);
      }
    },
    [
      activeRightPanel,
      browserView,
      dockedFile,
      resizableIdBase,
      setArtifactsOpen,
      sidecar,
    ],
  );

  const fileCardScrollRef = useRef<
    ReturnType<typeof keepFileCardPosition> | undefined
  >(undefined);
  useLayoutEffect(() => {
    if (!animatingRightPanel) {
      fileCardScrollRef.current?.finish();
      fileCardScrollRef.current = undefined;
    }
  }, [animatingRightPanel]);

  const dockedFileRef = useRef(dockedFile);
  useEffect(() => {
    const dockedChanged = dockedFileRef.current !== dockedFile;
    dockedFileRef.current = dockedFile;
    if (rightPanelOpenRef.current === rightPanelOpen && !dockedChanged) {
      return;
    }
    rightPanelOpenRef.current = rightPanelOpen;

    const cardPosition = takeFileCardPosition();
    const fileCardScroll =
      dockedFile && cardPosition
        ? keepFileCardPosition(cardPosition)
        : undefined;
    fileCardScrollRef.current = fileCardScroll;
    setAnimatingRightPanel(true);
    if (!rightPanelOpen && !dockedChanged) {
      // Remember the width now: the closing animation reports shrinking sizes,
      // so sampling those would reopen the panel a few pixels wide.
      const size = sidePanelRef.current?.getSize().asPercentage ?? 0;
      if (size > 0) {
        openSizeRef.current = `${size}%`;
      }
    }

    const openPercentage = Number.parseFloat(openSizeRef.current);
    setPinnedContentWidth(
      dockedFile || (dockedChanged && !rightPanelOpen)
        ? "440px"
        : Number.isFinite(openPercentage)
          ? `${openPercentage}cqw`
          : null,
    );

    // resize() rather than expand(): the library expands to `minSize` until it
    // has recorded a size of its own, which would reopen narrower than before.
    if (rightPanelOpen) {
      sidePanelRef.current?.resize(dockedFile ? 440 : openSizeRef.current);
    } else {
      sidePanelRef.current?.collapse();
    }

    let cancelled = false;
    const releaseWidth = () => {
      if (cancelled) return;
      setAnimatingRightPanel(false);
      setPinnedContentWidth(null);
    };
    const timeout = window.setTimeout(() => {
      // The flex transition starts on a paint, which may be much later
      // than resize(). Releasing the clip mid-transition rewraps restored
      // messages and repeatedly moves the history to its new bottom.
      const transition = rightPanelOpen
        ? groupElement.current
            ?.querySelector(":scope > [data-panel]:last-child")
            ?.getAnimations?.()
            .find(
              (animation) =>
                "transitionProperty" in animation &&
                animation.transitionProperty === "flex-grow",
            )
        : undefined;
      if (transition) {
        void transition.finished.then(releaseWidth, releaseWidth);
      } else {
        releaseWidth();
      }
    }, RIGHT_PANEL_ANIMATION_MS);

    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
      fileCardScroll?.cancel();
    };
  }, [dockedFile, rightPanelOpen, sidePanelRef, takeFileCardPosition]);

  useEffect(() => {
    if (!dockedFile || !groupElement.current) return;
    const observer = new ResizeObserver(() => {
      sidePanelRef.current?.resize(440);
    });
    observer.observe(groupElement.current);
    return () => observer.disconnect();
  }, [dockedFile, sidePanelRef]);

  const droppedArtifact =
    artifactsOpen &&
    autoOpenedArtifact &&
    autoOpenedArtifact === selectedArtifact &&
    isDroppedWriteFileArtifact({
      filepath: autoOpenedArtifact,
      messages: thread.messages,
      settled: !thread.isLoading && !thread.isThreadLoading,
    })
      ? autoOpenedArtifact
      : null;
  const phonePanel = isMobile && !initialNewChat;
  const focusAfterSheet = useRef<(() => void) | null>(null);
  useEffect(() => {
    if (!droppedArtifact) return;
    const focusInPanel =
      activeRightPanel === "artifacts" &&
      (phonePanel || !!document.activeElement?.closest("#artifacts"));
    const { closed, returnFocus } = leaveDroppedPreview();
    if (!focusInPanel) return;
    const moveFocus = () =>
      focusAfterDroppedWrite(droppedArtifact, returnFocus);
    // An open sheet keeps focus, and hides the conversation until it is gone.
    if (!phonePanel) moveFocus();
    else if (closed) focusAfterSheet.current = moveFocus;
  }, [activeRightPanel, droppedArtifact, leaveDroppedPreview, phonePanel]);

  useEffect(() => {
    if (activeRightPanel) {
      setRenderedRightPanel(activeRightPanel);
      return;
    }

    const timeout = window.setTimeout(() => {
      setRenderedRightPanel(null);
    }, RIGHT_PANEL_ANIMATION_MS);

    return () => {
      window.clearTimeout(timeout);
    };
  }, [activeRightPanel]);

  useEffect(() => {
    if (sidecarOpen && artifactsOpen) {
      setArtifactsOpen(false);
    }
  }, [artifactsOpen, setArtifactsOpen, sidecarOpen]);

  useEffect(() => {
    if (!browserEnabled && browserView?.open) {
      browserView.close();
    }
  }, [browserEnabled, browserView]);

  useEffect(() => {
    // Unknown binding hides content without erasing this thread's saved panel.
    // Only a positive agent binding retires the ordinary artifact selection.
    if (conversation.agent && (artifactsOpen || selectedArtifact)) {
      setArtifactsOpen(false);
      deselect();
    }
  }, [
    conversation.agent,
    artifactsOpen,
    selectedArtifact,
    setArtifactsOpen,
    deselect,
  ]);

  const rightPanelContent = useMemo(() => {
    if (renderedRightPanel === "artifacts" && !artifactsEnabled) return null;
    if (renderedRightPanel === "browser") {
      return <BrowserViewPanel threadId={threadId} className="size-full" />;
    }
    if (renderedRightPanel === "sidecar" && sidecar) {
      return <SidecarPanel />;
    }
    if (
      renderedRightPanel === "artifacts" &&
      selectedArtifact &&
      !modalFileOpen
    ) {
      return (
        <ArtifactFileDetail
          className="size-full"
          filepath={selectedArtifact}
          threadId={threadId}
        />
      );
    }
    if (renderedRightPanel === "artifacts") {
      return (
        <div className="relative flex size-full justify-center">
          <div className="absolute top-1 right-1 z-30">
            <Button
              size="icon-sm"
              variant="ghost"
              onClick={() => {
                setArtifactsOpen(false);
              }}
            >
              <XIcon />
            </Button>
          </div>
          {artifacts.length === 0 ? (
            <ConversationEmptyState
              icon={<FilesIcon />}
              title="No artifact selected"
              description="Select an artifact to view its details"
            />
          ) : (
            <div className="flex size-full max-w-(--container-width-sm) flex-col justify-center p-4 pt-8">
              <header className="shrink-0">
                <h2 className="text-lg font-medium">Artifacts</h2>
              </header>
              <ScrollArea className="min-h-0 grow">
                <ArtifactFileList
                  className="max-w-(--container-width-sm) p-4 pt-12"
                  files={artifacts}
                  threadId={threadId}
                />
              </ScrollArea>
            </div>
          )}
        </div>
      );
    }
    return null;
  }, [
    artifactsEnabled,
    modalFileOpen,
    renderedRightPanel,
    sidecar,
    selectedArtifact,
    threadId,
    artifacts,
    setArtifactsOpen,
  ]);

  const fileSheet = (
    <Sheet
      open={modalFileOpen}
      onOpenChange={setArtifactsOpen}
      historyEntry={false}
    >
      <SheetContent
        className="w-full max-w-none gap-0 border-l-0 p-0 sm:max-w-none [&>button]:hidden"
        aria-describedby={undefined}
        side="right"
        onInteractOutside={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => {
          event.preventDefault();
          // The modal removes background inertness as its focus scope unmounts.
          window.requestAnimationFrame(restorePreviewFocus);
        }}
      >
        <SheetHeader className="sr-only">
          <SheetTitle>{t.returnedFile.preview}</SheetTitle>
        </SheetHeader>
        {modalFileOpen && selectedArtifact && (
          <ArtifactFileDetail
            className="size-full"
            filepath={selectedArtifact}
            threadId={threadId}
            overlay
          />
        )}
      </SheetContent>
    </Sheet>
  );

  if (phonePanel) {
    return (
      <>
        <div className="relative size-full min-w-0">{children}</div>
        {fileSheet}
        <Sheet
          open={rightPanelOpen}
          onOpenChange={(open) => {
            if (open) {
              return;
            }
            if (sidecarOpen) {
              sidecar?.close();
            }
            if (browserViewOpen) {
              browserView?.close();
            }
            if (artifactsOpen) {
              setArtifactsOpen(false);
            }
          }}
        >
          <SheetContent
            className="w-[calc(100vw-1rem)] max-w-none gap-0 p-0 sm:max-w-md [&>button]:hidden"
            side="right"
            onCloseAutoFocus={(event) => {
              const moveFocus = focusAfterSheet.current;
              if (!moveFocus) return;
              focusAfterSheet.current = null;
              event.preventDefault();
              window.requestAnimationFrame(moveFocus);
            }}
          >
            <SheetHeader className="sr-only">
              <SheetTitle>
                {renderedRightPanel === "sidecar"
                  ? "Sidecar"
                  : renderedRightPanel === "browser"
                    ? "Browser"
                    : "Artifacts"}
              </SheetTitle>
              <SheetDescription>
                Browse the side panel for this conversation.
              </SheetDescription>
            </SheetHeader>
            <div className="min-h-0 flex-1 p-3 pt-10">{rightPanelContent}</div>
          </SheetContent>
        </Sheet>
      </>
    );
  }

  return (
    <>
      {fileSheet}
      <ResizablePanelGroup
        id={`${resizableIdBase}-group`}
        elementRef={groupElement}
        orientation="horizontal"
        onLayoutChanged={handlePanelGroupLayoutChanged}
        className={cn(
          "[container-type:inline-size] size-full min-h-0",
          // The panel library assigns widths on mount. Keep New chat full-width
          // until that layout is ready.
          initialNewChat && "[&>[data-panel]:last-child]:hidden!",
          // Embedded previews cannot take pointer events away from a divider drag.
          "[&:has(>[data-separator=active])>[data-panel]]:pointer-events-none",
          // The sized flex item is the library's own `[data-panel]` element, not
          // the child `className` lands on, so the open/close transition has to be
          // addressed from here.
          animatingRightPanel &&
            "[&>[data-panel]]:transition-[flex-grow] [&>[data-panel]]:duration-[280ms] [&>[data-panel]]:ease-out motion-reduce:[&>[data-panel]]:transition-none",
        )}
      >
        <ResizablePanel
          id={`${resizableIdBase}-chat`}
          minSize="30%"
          className="relative min-h-0 min-w-0"
        >
          <div className="relative size-full min-h-0 min-w-0" id="chat">
            {children}
          </div>
        </ResizablePanel>
        <ResizableHandle
          id={`${resizableIdBase}-separator`}
          withHandle
          disabled={!rightPanelOpen || dockedFile}
          className={cn(
            dockedFile && "w-px after:hidden [&>div]:hidden",
            "opacity-33 transition-opacity duration-200 ease-out hover:opacity-100 motion-reduce:transition-none",
            !rightPanelOpen && "pointer-events-none opacity-0",
          )}
        />
        <ResizablePanel
          id={`${resizableIdBase}-side`}
          panelRef={sidePanelRef}
          collapsible
          collapsedSize="0%"
          defaultSize={initialRightPanelSize}
          minSize={returnedFileSelected ? "0px" : "20%"}
          onResize={handleSidePanelResize}
          className="min-h-0 min-w-0"
        >
          <aside
            aria-hidden={!rightPanelOpen}
            className={cn(
              "bg-background size-full min-h-0 min-w-0 overflow-hidden transition-opacity duration-[280ms] ease-out motion-reduce:transition-none",
              rightPanelOpen ? "opacity-100" : "pointer-events-none opacity-0",
            )}
            id="artifacts"
          >
            <div
              className={cn(
                "ml-auto h-full",
                renderedRightPanel === "artifacts" && !selectedArtifact
                  ? "p-4"
                  : "p-0",
              )}
              style={
                pinnedContentWidth === null
                  ? undefined
                  : { width: pinnedContentWidth }
              }
            >
              {rightPanelContent}
            </div>
          </aside>
        </ResizablePanel>
      </ResizablePanelGroup>
    </>
  );
};

export { ChatBox };
