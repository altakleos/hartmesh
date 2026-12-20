"use client";

import { useVirtualizer } from "@tanstack/react-virtual";
import {
  useCallback,
  useImperativeHandle,
  useLayoutEffect,
  useRef,
  useState,
  type ComponentProps,
  type ReactNode,
  type RefObject,
} from "react";

const VIRTUALIZATION_THRESHOLD = 60;

export function calculateScrollMargin(
  rootTop: number,
  scrollParentTop: number,
  scrollTop: number,
) {
  return Math.max(0, rootTop - scrollParentTop + scrollTop);
}

export function VirtualThreadList<T extends { thread_id: string }>({
  estimateSize,
  readSizes,
  initialSizes,
  initialOffset,
  gap = 0,
  itemKey,
  items,
  listLabel,
  precedingSection,
  renderItem,
  scrollParentSelector,
}: {
  estimateSize: number;
  readSizes?: RefObject<(() => number[]) | null>;
  initialSizes?: number[];
  initialOffset?: number;
  gap?: number;
  itemKey?: (item: T) => string;
  items: readonly T[];
  listLabel?: string;
  precedingSection?: RefObject<HTMLElement | null>;
  renderItem: (
    thread: T,
    index: number,
    layout?: ComponentProps<"li">,
  ) => ReactNode;
  scrollParentSelector: string;
}) {
  const rootRef = useRef<HTMLElement | null>(null);
  const setRoot = useCallback((root: HTMLElement | null) => {
    rootRef.current = root;
  }, []);
  const Root = listLabel ? "ul" : "div";
  const getScrollElement = useCallback(
    () => rootRef.current?.closest<HTMLElement>(scrollParentSelector) ?? null,
    [scrollParentSelector],
  );
  const [scrollMargin, setScrollMargin] = useState(0);
  useLayoutEffect(() => {
    const root = rootRef.current;
    const scrollParent = getScrollElement();
    if (!root || !scrollParent) return;
    const measure = () =>
      setScrollMargin(
        calculateScrollMargin(
          root.getBoundingClientRect().top,
          scrollParent.getBoundingClientRect().top,
          scrollParent.scrollTop,
        ),
      );
    measure();
    const section = precedingSection?.current;
    if (items.length < VIRTUALIZATION_THRESHOLD || !section) return;
    const observer = new ResizeObserver(measure);
    observer.observe(section);
    return () => observer.disconnect();
  }, [getScrollElement, items.length, precedingSection]);
  const virtualizer = useVirtualizer({
    initialOffset: initialOffset ?? 0,
    count: items.length,
    estimateSize: (index) => initialSizes?.[index] ?? estimateSize,
    getItemKey: (index) => {
      const item = items[index];
      return item ? (itemKey?.(item) ?? item.thread_id) : index;
    },
    getScrollElement,
    overscan: 8,
    scrollMargin,
  });

  useImperativeHandle(
    readSizes,
    () => () => virtualizer.measurementsCache.map((item) => item.size),
    [virtualizer],
  );

  if (items.length < VIRTUALIZATION_THRESHOLD) {
    return (
      <Root
        ref={setRoot}
        role={listLabel ? "list" : undefined}
        aria-label={listLabel}
        className="flex w-full flex-col"
        style={{ gap: `${gap}px` }}
      >
        {items.map((item, index) => renderItem(item, index))}
      </Root>
    );
  }

  return (
    <Root
      ref={setRoot}
      role={listLabel ? "list" : undefined}
      aria-label={listLabel}
      className="relative w-full"
      style={{ height: `${virtualizer.getTotalSize()}px` }}
    >
      {virtualizer.getVirtualItems().map((virtualRow) => {
        const thread = items[virtualRow.index];
        if (!thread) return null;
        const layout = {
          ref: virtualizer.measureElement,
          "data-index": virtualRow.index,
          className: "absolute top-0 left-0 w-full",
          style: {
            paddingBottom: `${gap}px`,
            transform: `translateY(${virtualRow.start - scrollMargin}px)`,
          },
        };
        return listLabel ? (
          renderItem(thread, virtualRow.index, layout)
        ) : (
          <div key={virtualRow.key} {...layout}>
            {renderItem(thread, virtualRow.index)}
          </div>
        );
      })}
    </Root>
  );
}
