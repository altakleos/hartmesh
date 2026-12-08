import { describe, expect, it } from "@rstest/core";

import { replyFileKind } from "@/core/artifacts/file-kind";
import { enUS } from "@/core/i18n/locales/en-US";

describe("plain names for returned file types", () => {
  it.each([
    ["notes.docx", "Word document"],
    ["counts.XLSX", "Excel spreadsheet"],
    ["review.pptx", "PowerPoint presentation"],
    ["minutes.pdf", "PDF"],
    ["notes.md", "Text document"],
    ["notes.txt", "Text document"],
    ["photo.webp", "Picture"],
    ["records.json", "JSON file"],
    ["README", "File"],
  ])("%s has a plain kind", (name, kind) => {
    expect(replyFileKind(name, enUS.reply)).toBe(kind);
  });
});
