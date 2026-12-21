"use client";

import type { AnchorHTMLAttributes, ImgHTMLAttributes } from "react";
import remarkGfm from "remark-gfm";
import type { StreamdownProps } from "streamdown";

import {
  SafeMessageResponse,
  toStreamdownComponents,
} from "@/core/streamdown/components";
import { rehypeSanitizeStep } from "@/core/streamdown/plugins";

import { extractReactNodeText } from "../citations/citation-link";

/** The most of a service's text a card shows; the Gateway keeps no more. */
export const SERVICE_TEXT_LIMIT = 16_000;

/**
 * Text a remote service wrote is Markdown and nothing more: HTML stays as the
 * characters it was written with, and an image is its description, so the
 * page never asks a host the service named for anything.
 */
type MarkdownNode = {
  type: string;
  value?: string;
  alt?: string | null;
  children?: MarkdownNode[];
};

function asText(node: MarkdownNode): MarkdownNode {
  if (node.type === "html") return { type: "text", value: node.value ?? "" };
  if (node.type === "image" || node.type === "imageReference")
    return { type: "text", value: node.alt ?? "" };
  if (Array.isArray(node.children)) node.children = node.children.map(asText);
  return node;
}

function remarkServiceText() {
  return (tree: MarkdownNode) => {
    asText(tree);
  };
}

const remarkPlugins = [
  [remarkGfm, { singleTilde: false }],
  remarkServiceText,
] as StreamdownProps["remarkPlugins"];
const rehypePlugins = [rehypeSanitizeStep] as StreamdownProps["rehypePlugins"];

/**
 * A link shows its own address beside its words, so words cannot pass for
 * another address. Only an absolute web address is followed, in a new tab.
 */
function ServiceLink({ href, children }: AnchorHTMLAttributes<HTMLElement>) {
  const target = typeof href === "string" ? href : "";
  if (!target) return <>{children}</>;
  const address = target.replace(/^mailto:/i, "");
  const shown = /^https?:\/\//i.test(address) ? (
    <a
      href={address}
      target="_blank"
      rel="noopener noreferrer nofollow"
      className="text-primary [overflow-wrap:anywhere] underline underline-offset-2"
    >
      {address}
    </a>
  ) : (
    <span className="[overflow-wrap:anywhere]">{address}</span>
  );
  if (extractReactNodeText(children) === address) return shown;
  return (
    <>
      {children} ({shown})
    </>
  );
}

function ServiceImage({ alt }: ImgHTMLAttributes<HTMLElement>) {
  return <>{alt ?? ""}</>;
}

const components = toStreamdownComponents({
  a: ServiceLink,
  img: ServiceImage,
});

function limitMessage(text: string) {
  if (text.length <= SERVICE_TEXT_LIMIT) return text;
  // The Gateway counts code points. A JS slice takes UTF-16 offsets.
  let offset = 0;
  let count = 0;
  for (const character of text) {
    if (count === SERVICE_TEXT_LIMIT) return text.slice(0, offset) + "…";
    offset += character.length;
    count++;
  }
  return text;
}

export function ServiceMarkdown({ text }: { text: string }) {
  const bounded = limitMessage(text);
  return (
    <SafeMessageResponse
      className="theme-message [overflow-wrap:anywhere]"
      mode="static"
      parseIncompleteMarkdown={false}
      plugins={{}}
      remarkPlugins={remarkPlugins}
      rehypePlugins={rehypePlugins}
      components={components}
    >
      {bounded}
    </SafeMessageResponse>
  );
}
