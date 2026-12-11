"use client";

import {
  CircleCheckIcon,
  InfoIcon,
  Loader2Icon,
  OctagonXIcon,
  TriangleAlertIcon,
} from "lucide-react";
import { useAppearanceGround } from "@/core/appearance/context";
import { useEffect, useRef } from "react";
import { Toaster as Sonner } from "sonner";

import { useI18n } from "@/core/i18n/hooks";

const frontNotice =
  '[data-sonner-toast][data-front="true"][data-mounted="true"][data-removed="false"]';

function Toaster({ id, inline = false }: { id?: string; inline?: boolean }) {
  const ground = useAppearanceGround();
  const { t } = useI18n();
  const container = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (inline) return;
    const root = container.current;
    if (!root) return;

    let notice: HTMLElement | null = null;
    const style = document.documentElement.style;
    const measure = () => {
      const next = root.querySelector<HTMLElement>(frontNotice);
      if (notice !== next) {
        resize.disconnect();
        notice = next;
        if (notice) resize.observe(notice);
      }
      if (notice) {
        style.setProperty(
          "--notice-space",
          `calc(${notice.offsetHeight + 16}px + env(safe-area-inset-bottom))`,
        );
      } else {
        style.removeProperty("--notice-space");
      }
    };
    const resize = new ResizeObserver(measure);
    const changes = new MutationObserver(measure);
    changes.observe(root, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ["data-front", "data-mounted", "data-removed"],
    });
    measure();
    return () => {
      resize.disconnect();
      changes.disconnect();
      style.removeProperty("--notice-space");
    };
  }, [inline]);

  return (
    <div ref={container} className={inline ? "w-full min-w-0" : undefined}>
      <Sonner
        id={id}
        className={
          inline
            ? "workspace-notices workspace-notices-inline"
            : "workspace-notices"
        }
        theme={ground === "dark" ? "dark" : "light"}
        position="bottom-center"
        visibleToasts={1}
        closeButton
        duration={6000}
        offset={{ bottom: "calc(8px + env(safe-area-inset-bottom))" }}
        mobileOffset={{ bottom: "calc(8px + env(safe-area-inset-bottom))" }}
        toastOptions={{ closeButtonAriaLabel: t.common.dismiss }}
        icons={{
          success: <CircleCheckIcon className="size-4" />,
          info: <InfoIcon className="size-4" />,
          warning: <TriangleAlertIcon className="size-4" />,
          error: <OctagonXIcon className="size-4" />,
          loading: <Loader2Icon className="size-4 animate-spin" />,
        }}
      />
    </div>
  );
}

export { Toaster };
