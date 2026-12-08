import type { Translations } from "@/core/i18n/locales/types";

export function replyFileKind(
  name: string,
  copy: Translations["reply"],
): string {
  const dot = name.lastIndexOf(".");
  const extension = dot > 0 ? name.slice(dot + 1).toLowerCase() : "";
  switch (extension) {
    case "doc":
    case "docx":
      return copy.word;
    case "xls":
    case "xlsx":
      return copy.excel;
    case "ppt":
    case "pptx":
      return copy.powerpoint;
    case "pdf":
      return copy.pdf;
    case "md":
    case "txt":
      return copy.text;
    case "jpg":
    case "jpeg":
    case "png":
    case "gif":
    case "bmp":
    case "tif":
    case "tiff":
    case "ico":
    case "webp":
    case "svg":
    case "heic":
    case "avif":
      return copy.picture;
    default:
      return extension
        ? copy.genericFile(extension.toUpperCase())
        : copy.unnamedKind;
  }
}
