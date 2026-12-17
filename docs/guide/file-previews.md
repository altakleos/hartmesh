> Upstream reference: examples of upstream UI and optional features may differ
> from HartMesh. See [HartMesh product scope](../FRONTEND_ISOLATION.md#product-scope)
> and [this adoption record](../plans/2026-11-16-upstream-adoption.md) for supported
> surfaces, adaptations and deferred behavior.

# File attachments and previews

## HartMesh Office file previews

When the Gateway configuration enables the installed Office presentation,
select an `.xlsx`, `.docx` or `.pptx` produced in an ordinary chat to read
it in the file panel. Download retrieves the complete original file.

- A workbook shows up to 200 rows and 12 columns per visible worksheet, within
  a shared 5,000-cell budget. Formula cells show their saved value when present
  and their formula text when a saved result is missing. If Excel stores a
  formula once for a range, each cell shows its own adjusted references.
- A Word document shows its body text, lists and tables in reading order.
- A slide deck shows the text and speaker notes of up to 60 visible slides.

The preview reports omissions. Pictures, charts and embedded objects remain in
the original download. Synth conversations, attachments,
My Files and Shared retain their file download behavior.

## Attachments and downloads

Attachments show individual ready, uploading, uploaded, failed and cancelled states.
Failed uploads retain per-file error details; session-state messages remain localized.
Retry a failed file or remove it before sending again; successful uploads and the
message draft are retained. File cards share format icons and preserve extensions
in long filenames. Sent attachments open in the right-hand artifact panel.
Single-file downloads show preparation and retry feedback while preventing duplicate
requests. Unsupported formats offer the original file for download.
Public Showcase files keep their standalone viewer and download controls available
without requiring sign-in.

## Saved HTML and SVG previews

Open the file in the chat, choose **More** in the file panel, then choose
**Open in new window**. HartMesh displays HTML in a sandboxed frame and SVG
as an image. Choose **Download** to save the original file. The Gateway
serves direct links to these files as attachments.

![Open in new window in the file menu beside a sales report](assets/file-previews/entry.png)

In a saved HTML report, relative links and resources resolve against the file's
address and its first base address. An empty or malformed base falls back to
the saved file. A base that sets only a link target keeps that target.

If the base address is empty, links to sections in the same file still work
when the report disables scripts. For example, **See monthly totals** in
[this phone preview](assets/file-previews/phone.png) jumps to the detailed
figures in the same report. HartMesh uses a nested sandboxed document for
these reports. Older reports with section links and no doctype may look
different because the browser renders them in standards mode.

The viewer does not fetch protected resources on behalf of the report.
If an image or stylesheet requires sign-in, it may be missing from the
preview.

## Additional preview formats

Deployments can add binary readers through the optional `artifactPreviews` browser
contribution; see the [plugin contract](../full-stack-plugins.md#artifact-previews).

## Quote and rewrite a passage

In a personal conversation, select up to 12,000 characters in a Markdown
artifact or its source editor. **Add to conversation** attaches the passage to
the main composer. **Ask in side chat** opens a follow-up. Both include the
file path and source lines when available. You can attach several quotations
before sending your question.

For an output you can edit, select **Rewrite selection**, describe the change,
and choose **Rewrite selection** in the side-chat composer. Choose **Send** to
ask a regular question. When the answer arrives, choose **Review replacement**
to inspect or adjust it. **Apply to draft** replaces the selected span in the
local editor. **Save** checks the file revision and writes the draft.

You can quote a bounded preview. Choose **Load full file** before rewriting.
Rendered Markdown supports rewrites where the selected text maps to exact
source offsets. **View source** lets you select an exact range in other text
files or when Markdown hides formatting. Installed readers, binary previews,
and synth conversations keep their own file controls.

The pending edit belongs to the current account, conversation, draft and
revision. Clearing the selected references, discarding the side chat or
switching conversations cancels it. If another change makes the proposal
stale, reselect the passage against the current source.

## Upstream Office browser extension

In upstream DeerFlow, the optional [Office preview package](../../examples/deerflow-extension-office-preview/README.md)
adds read-only XLSX, DOCX and PPTX readers with search, worksheet/page navigation,
Word outlines, PowerPoint thumbnails and per-file reading preferences. It requires
the artifact-preview host contribution and operator installation; it is not enabled
by a catalog entry alone. Legacy binary Office files retain the download fallback.
Previews also work over LAN HTTP. Reading preferences use the file's ETag when
available, with an optional content hash on secure origins; without either, files
still open but reading preferences are not restored.
Office preview validates ZIP metadata before loading, prepares files in a cancellable
Worker with a deadline, and limits XML/layout and image sizes before DOM rendering.
Word XML/model preparation and PPT conversion run in that Worker; the UI receives
bounded models with images and document relationships preserved.
Files exceeding preview budgets retain the original-file download fallback.

See the [Office package guide](../../examples/deerflow-extension-office-preview/README.md)
for installation, supported formats, resource limits and validation commands.
