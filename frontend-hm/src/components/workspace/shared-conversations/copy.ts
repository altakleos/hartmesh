import { useI18n } from "@/core/i18n/hooks";
import { SnapshotError } from "@/core/shared-conversations/api";

export function useSnapshotCopy() {
  const { locale, t } = useI18n();
  const zh = locale === "zh-CN";
  const product = t.pages.appName;
  return {
    locale,
    product,
    damaged: zh
      ? "无法读取此共享对话。以下是它在公司共享中的文件夹当前包含的内容。"
      : "The shared conversation could not be read. These are the current contents of its folder in Company shared.",
    moreFolderFiles: zh
      ? "此处仅显示部分文件夹内容。"
      : "Only part of the folder is shown here.",
    folderFiles: zh ? "查看文件夹中的当前文件" : "View current folder files",
    outside: zh
      ? "如需发送给公司外部的人员，请使用对话标题栏中的“导出”下载对话记录。"
      : "For someone outside the company, use Export in the conversation header to download the transcript.",
    group: zh ? "对话" : "Conversations",
    shareConversation: zh
      ? "与所有人分享此对话"
      : "Share conversation with everyone",
    more: zh ? "加载更多对话" : "Load more conversations",
    confirm: zh ? "分享" : "Share",
    cancel: t.common.cancel,
    retry: t.files.retry,
    loading: t.common.loading,
    download: t.files.download,
    audience: (company: string | null) =>
      zh
        ? `${company ?? "公司"}的所有人都可以阅读此副本及其文件。`
        : `Everyone at ${company ?? "the company"} can read this copy and its files.`,
    after: (company: string | null) =>
      zh
        ? `分享后，${company ?? "公司"}中可读取公司共享的所有人都能阅读这些消息并打开文件。`
        : `After sharing, everyone with access to Company shared at ${company ?? "the company"} can read these messages and open these files.`,
    freeze: zh
      ? "仅分享当前可见的消息和对话中提供的文件。后续消息、工具步骤以及未作为结果提供的附件不会被包含。"
      : "This copy includes the visible messages and the files presented in the conversation. Later messages, tool steps and attachments that were never presented stay out.",
    count: (n: number) =>
      zh ? `${n} 条消息` : `${n} ${n === 1 ? "message" : "messages"}`,
    shared: (company: string | null) =>
      zh
        ? `已与${company ?? "公司"}的所有人分享至「对话」。`
        : `Shared with everyone at ${company ?? "the company"}, in Conversations.`,
    already: zh ? "此版本已分享。" : "This version is already shared.",
    open: zh ? "打开" : "Open",
    undo: t.shared.undo,
    unknown: zh ? "已离开的成员" : "a former member",
    untitled: t.pages.untitled,
    partial: zh
      ? "仅显示部分已分享对话。"
      : "Only part of the shared conversation list is shown.",
    readError: zh
      ? "无法读取已分享的对话。"
      : "Shared conversations could not be read.",
    unavailable: zh
      ? "此对话不可用或未分享。"
      : "This conversation is unavailable or is no longer shared.",
    missing: zh ? "不再分享" : "No longer shared",
    files: zh ? "文件" : "Files",
    transcript: zh ? "文字记录" : "Transcript",
    user: zh ? "用户" : "User",
    by: (who: string, date: string) =>
      zh ? `${who}于${date}分享` : `Shared by ${who} on ${date}`,
    with: (name: string) =>
      zh ? `与${name}的对话` : `Conversation with ${name}`,
    continue: zh ? `使用${product}继续` : `Continue with ${product}`,
    continueWith: (name: string) =>
      zh ? `与${name}继续对话` : `Continue with ${name}`,
    intoHome: (name: string, n: number) =>
      zh
        ? `仍可用的文件（${n} 个）将复制到你与 ${name} 的新对话中。只有该对话中的人可以在那里打开这些文件。`
        : `The available files (${n}) will be copied into your new conversation with ${name}. Only the people in that conversation can open them there.`,
    reason: (name: string, reason?: string) => {
      if (reason === "no_access")
        return zh
          ? `与 ${name} 继续需要拥有 ${name} 的访问权限。接下来可由 ${product} 回答。`
          : `Continuing with ${name} needs access to ${name}. ${product} can answer here.`;
      if (reason === "paused" || reason === "unavailable")
        return zh
          ? `${name}${reason === "paused" ? "已暂停" : "暂不可用"}。接下来可由${product}回答。`
          : `${name} is ${reason === "paused" ? "paused" : "unavailable"}. ${product} can answer here.`;
      return null;
    },
    changedAnswerer: zh
      ? "可回答此对话的对象已更改。请确认后再继续。"
      : "Who can answer has changed. Review the choice before continuing.",
    fallback: (who: string) =>
      zh
        ? `接下来将由${product}而非${who}回答。`
        : `${product} will answer, not ${who}.`,
    remove: t.shared.remove,
    removeTitle: zh
      ? "从公司共享中移除此对话？"
      : "Remove this conversation from Company shared?",
    retained: zh ? "保留的文件" : "Files kept",
    removed: zh ? "已从公司共享中移除。" : "Removed from Company shared.",
    copies: zh
      ? "已继续此对话的人将保留其对话和文件副本。"
      : "People who continued from it keep their conversations and their copies of the files.",
    agentCopies: (name: string) =>
      zh
        ? `已存入${name}文件中的副本也将保留。`
        : `Any copies already in ${name}’s files stay there.`,
    copyReason: (reason: string) => {
      const reasons: Record<string, [string, string]> = {
        no_longer_shared: ["no longer shared", "不再共享"],
        access_denied: ["access changed", "访问权限已更改"],
        changed: ["the source changed", "源文件已更改"],
        storage_full: ["storage is full", "存储空间已满"],
        too_large: ["file is too large", "文件过大"],
      };
      return (
        reasons[reason]?.[zh ? 1 : 0] ??
        (zh ? "文件暂不可用" : "file is unavailable")
      );
    },
    alias: (names: string[]) =>
      zh ? `也叫作 ${names.join("、")}` : `Also named ${names.join(", ")}`,
    failedFiles: zh ? "未复制" : "Not copied",
    retryFiles: zh ? "重试复制文件" : "Retry copying files",
    copied: (title: string, who: string, date: string, source?: string) =>
      zh
        ? `复制自${who}于${date}分享的${source ? "与" + source + "的" : ""}对话《${title}》。`
        : source
          ? `Copied from “${title}”, a conversation with ${source} that ${who} shared on ${date}.`
          : `Copied from “${title}”, a conversation ${who} shared on ${date}.`,
    retired: (who: string, date: string) =>
      zh
        ? `复制自${who}于${date}分享的对话，该对话已从公司共享中移除。`
        : `Copied from a conversation ${who} shared on ${date}, since removed from Company shared.`,
    answers: (name: string, other?: string) =>
      zh
        ? `接下来由${name}${other ? "而非" + other : ""}回答。`
        : `${name} answers from here${other ? ", not " + other : ""}.`,
    error: (error: unknown) => {
      if (error instanceof SnapshotError) {
        if (typeof error.detail === "string" && error.detail !== "Not Found")
          return error.detail;
        if (
          error.detail &&
          typeof error.detail === "object" &&
          "message" in error.detail &&
          typeof error.detail.message === "string"
        )
          return error.detail.message;
        const detail = error.detail;
        if (detail && typeof detail === "object" && "code" in detail) {
          switch (detail.code) {
            case "finish-current-turn":
              return zh
                ? "请等待当前轮次结束后再分享。"
                : "Finish the current turn before sharing.";
            case "continuation_interrupted":
              return zh
                ? "之前的尝试可能已创建对话或复制了文件。当原先的选择可用时，请使用同一选项重试。"
                : "Your previous attempt may already have created the conversation or copied a file. Retry the original choice when it is available.";
            case "answerer_changed":
              return zh
                ? "可回答此对话的对象已更改。请重新确认。"
                : "Who can answer has changed. Review the choice again.";
            case "snapshot-acknowledgement-required":
              return zh
                ? "请确认谁将能够阅读这些消息和文件。"
                : "Confirm who will be able to read these messages and files.";
            case "snapshot-changed":
              return zh
                ? "对话已更改，请重新确认。"
                : "The conversation changed. Review it again.";
            case "conversation-empty":
              return zh
                ? "此对话尚无可分享的消息。"
                : "This conversation has no messages to share.";
            case "snapshot-file-count":
              return zh
                ? "每份共享副本最多包含 64 个文件。"
                : "A shared copy can include up to 64 files.";
            case "snapshot-path-limit":
              return zh
                ? "共享目标文件夹路径超过 1,024 个字符。请缩短嵌套文件夹名称。"
                : "The destination folder path exceeds 1,024 characters. Shorten the nested folder names.";
            case "snapshot-path-depth":
              return zh
                ? "公司共享中的文件路径最多包含 16 段（包括文件名）。请减少嵌套文件夹。"
                : "A file path in Company shared can have up to 16 parts, including its name. Use fewer nested folders.";
            case "snapshot-source-path-limit":
              return zh
                ? "源文件路径超过 4,096 个字符。请缩短文件或文件夹名称。"
                : "A source file path exceeds 4,096 characters. Shorten its file or folder names.";
            case "snapshot-message-count":
              return zh
                ? "每份共享副本最多包含 10,000 条消息。"
                : "A shared copy can include up to 10,000 messages.";
            case "snapshot-manifest-limit":
              return zh
                ? "包含消息和文件清单的快照数据超过 10 MiB。"
                : "The snapshot manifest, including messages and file details, exceeds 10 MiB.";
            case "snapshot-transcript-limit":
              return zh
                ? "Markdown 对话记录超过 10 MiB。"
                : "The Markdown transcript exceeds 10 MiB.";
            case "snapshot-file-limit":
              return zh
                ? "单个共享文件不能超过 20 MiB。"
                : "An individual shared file exceeds 20 MiB.";
            case "snapshot-total-limit":
              return zh
                ? "要共享的文件总大小超过 100 MiB。"
                : "The files to share exceed 100 MiB in total.";
            case "snapshot-limit":
              return zh
                ? "此对话超出单次分享的限制。"
                : "This conversation exceeds the limit for one shared copy.";
            case "snapshot-file-changed":
              return zh
                ? "分享期间文件已更改，请重试。"
                : "A file changed while sharing. Try again.";
            case "shared-busy":
              return zh
                ? "公司共享正忙，请稍后重试。"
                : "Company shared is busy. Try again.";
            case "snapshot-file-conflict":
              if ("publisher" in detail && typeof detail.publisher === "string")
                return zh
                  ? `${detail.publisher}已在公司共享中的该位置放置其他文件，请联系该成员或管理员。`
                  : `${detail.publisher} already put a different file there. Ask them or an administrator to remove it.`;
              return zh
                ? "公司共享中的该位置已有文件。请联系管理员。"
                : "There is another file at that place in Company shared. Ask an administrator to remove it.";
            case "unrecorded-file":
              return zh
                ? "公司共享中的该位置已有未记录发布者的文件。请联系管理员。"
                : "A file nobody published is at that place in Company shared. Ask an administrator to remove it.";
          }
        }
        if (error.status === 404 || error.status === 410)
          return zh
            ? "此对话不可用或不再分享。"
            : "This conversation is unavailable or is no longer shared.";
        if (error.status === 409)
          return zh
            ? "对话或共享状态已更改，请刷新后重试。"
            : "The conversation or its sharing state changed. Refresh and try again.";
      }
      return zh
        ? "无法完成此操作。请重试。"
        : "This operation could not be completed. Try again.";
    },
  };
}
