"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from "@/components/ui/breadcrumb";
import { SidebarTrigger } from "@/components/ui/sidebar";
import { useI18n } from "@/core/i18n/hooks";
import { cn } from "@/lib/utils";

export function WorkspaceContainer({
  className,
  children,
  ...props
}: React.ComponentProps<"div">) {
  return (
    <div className={cn("flex h-screen w-full flex-col", className)} {...props}>
      {children}
    </div>
  );
}

export function WorkspaceHeader({
  className,
  children,
  breadcrumbSection,
  backLink,
  titleAsHeading,
  ...props
}: React.ComponentProps<"header"> & {
  breadcrumbSection?: { label: string; href: string };
  backLink?: React.ReactNode;
  titleAsHeading?: boolean;
}) {
  const { t } = useI18n();
  const pathname = usePathname();
  const parts = pathname?.split("/").filter(Boolean) ?? [];
  const segments = parts.slice(0, 2);
  const section = segments[1];
  const title =
    parts.length === 2 &&
    parts[0] === "workspace" &&
    section &&
    !breadcrumbSection &&
    !children &&
    [
      "attention",
      "chats",
      "synths",
      "files",
      "scheduled-tasks",
      "spaces",
      "agents",
    ].includes(section)
      ? nameOfSegment(section, t)
      : null;
  const Title = (titleAsHeading ?? section === "synths") ? "h1" : "span";
  return (
    <header
      data-theme-part="bar"
      className={cn(
        "top-0 right-0 left-0 z-20 flex shrink-0 items-center justify-between gap-2 border-b backdrop-blur-sm transition-[width,height] ease-out",
        title || backLink
          ? "h-14"
          : "h-16 group-has-data-[collapsible=icon]/sidebar-wrapper:h-12",
        className,
      )}
      {...props}
    >
      {/* Under 12rem, a small phone with large text, a way back gets the
          padding's room and wraps before it is cut. */}
      <div className="@container w-full min-w-0">
        <div className="flex min-w-0 items-center gap-2 px-2 sm:px-4 @max-[12rem]:gap-0 @max-[12rem]:px-0 @max-[12rem]:*:gap-0 @max-[12rem]:*:px-0! @max-[12rem]:[&_.truncate]:wrap-anywhere @max-[12rem]:[&_.truncate]:whitespace-normal">
          <SidebarTrigger />
          {backLink ??
            (title ? (
              <Title
                data-theme-heading=""
                className="min-w-0 truncate text-sm font-medium"
              >
                {title}
              </Title>
            ) : (
              <Breadcrumb>
                <BreadcrumbList>
                  {segments?.[0] && (
                    <BreadcrumbItem className="hidden md:block">
                      {segments[1] === "agents" ? (
                        // Custom agents are reached from Settings, which is a dialog.
                        <span>{t.settings.title}</span>
                      ) : (
                        <BreadcrumbLink asChild>
                          <Link href={`/${segments[0]}`}>
                            {nameOfSegment(segments[0], t)}
                          </Link>
                        </BreadcrumbLink>
                      )}
                    </BreadcrumbItem>
                  )}
                  {segments?.[1] && (
                    <>
                      <BreadcrumbSeparator className="hidden md:block" />
                      <BreadcrumbItem>
                        {segments.length >= 2 ? (
                          <BreadcrumbLink asChild>
                            <Link
                              href={
                                breadcrumbSection?.href ??
                                `/${segments[0]}/${segments[1]}`
                              }
                            >
                              {breadcrumbSection?.label ??
                                nameOfSegment(segments[1], t)}
                            </Link>
                          </BreadcrumbLink>
                        ) : (
                          <BreadcrumbPage>
                            {breadcrumbSection?.label ??
                              nameOfSegment(segments[1], t)}
                          </BreadcrumbPage>
                        )}
                      </BreadcrumbItem>
                    </>
                  )}
                  {segments?.[1] === "synths" &&
                    pathname?.endsWith("/company") && (
                      <>
                        <BreadcrumbSeparator />
                        <BreadcrumbItem>
                          <BreadcrumbPage>
                            {t.synths.company.title}
                          </BreadcrumbPage>
                        </BreadcrumbItem>
                      </>
                    )}
                  {children && (
                    <>
                      <BreadcrumbSeparator />
                      {children}
                    </>
                  )}
                </BreadcrumbList>
              </Breadcrumb>
            ))}
        </div>
      </div>
    </header>
  );
}

export function WorkspaceBody({
  className,
  children,
  ...props
}: React.ComponentProps<"div">) {
  return (
    <div
      className={cn(
        "relative flex min-h-0 w-full flex-1 flex-col items-center",
        className,
      )}
      {...props}
    >
      <div className="flex h-full w-full flex-col items-center">{children}</div>
    </div>
  );
}

function nameOfSegment(
  segment: string | undefined,
  t: ReturnType<typeof useI18n>["t"],
) {
  if (!segment) return t.common.home;
  if (segment === "workspace") return t.breadcrumb.workspace;
  if (segment === "chats") return t.breadcrumb.chats;
  if (segment === "files") return t.files.pageTitle;
  if (segment === "attention") return t.attention.title;
  if (segment === "scheduled-tasks") return t.sidebar.scheduledTasks;
  if (segment === "spaces") return t.storageSpaces.title;
  if (segment === "instances" || segment === "synths")
    return t.synths.list.title;
  if (segment === "agents") return t.settings.sections.customAgents;
  return segment[0]?.toUpperCase() + segment.slice(1);
}
