import { useI18n } from "../hooks";
import type { Locale } from "../locale";

// Its own module, so that only the pages which show these words carry them.
// Download all my data
export type AccountExportTranslations = {
  menuItem: string;
  title: string;
  description: string;
  onlyYours: string;
  closeAnytime: string;
  keepsGoing: string;
  start: string;
  preparing: string;
  stop: string;
  stopped: string;
  deleted: string;
  singleFile: string;
  download: string;
  downloaded: string;
  lessThanMB: string;
  keptWhileDownloading: string;
  allDownloaded: string;
  whatIsInside: string;
  deleteNow: string;
  deleteFailed: string;
  gone: string;
  noSpace: string;
  failed: string;
  tryAgain: string;
  busy: string;
  unavailable: string;
  loadFailed: string;
  conversationsProgress: (done: number, total: number) => string;
  filesProgress: (done: number, total: number) => string;
  ready: (time: string) => string;
  part: (number: number, count: number) => string;
  downloadPart: (number: number, count: number) => string;
  multiPart: (count: number) => string;
  megabytes: (amount: string) => string;
  gigabytes: (amount: string) => string;
  availableUntil: (time: string) => string;
  todayAt: (time: string) => string;
  skipped: (count: number) => string;
  noSpaceAdmin: (provider: string) => string;
};

const english = (product: string): AccountExportTranslations => ({
  menuItem: "Download all my data",
  title: "Download all my data",
  description: `A copy of what you have in ${product}: your conversations and their files, My files, what ${product} remembers about you, your scheduled tasks and your settings. A list of everything in it is inside the download.`,
  onlyYours:
    "Only your own work: nothing from anyone else, and none of your saved passwords, keys or connection settings.",
  closeAnytime: "Preparing can take a while. You can close this and come back.",
  keepsGoing: "You can close this and come back. It keeps going.",
  start: "Prepare my download",
  preparing: "Preparing your download…",
  stop: "Stop preparing",
  stopped: "Stopped. Nothing was prepared.",
  deleted: "The download was deleted. Nothing in your account was deleted.",
  singleFile: "Your download",
  download: "Download",
  downloaded: "Downloaded",
  lessThanMB: "less than 1 MB",
  keptWhileDownloading: "Kept for as long as a file is downloading.",
  allDownloaded:
    "Everything is downloaded. This copy is deleted in a few minutes; until then you can download any file again. Nothing in your account is deleted.",
  whatIsInside: "What is in it",
  deleteNow: "Delete this download",
  deleteFailed: "The download could not be deleted. Try again.",
  gone: "Your earlier download has been deleted. You can prepare a new one.",
  noSpace: `Your download cannot be prepared: ${product} is out of room. Ask an administrator.`,
  failed: "Your download could not be prepared. Try again.",
  tryAgain: "Try again",
  busy: "Other people's downloads are being prepared right now. Try again in a few minutes.",
  unavailable: "Downloading all your data is not offered here.",
  loadFailed: `${product} could not check on your download.`,
  conversationsProgress: (done: number, total: number) =>
    `Conversations: ${done} of ${total}`,
  filesProgress: (done: number, total: number) => `Files: ${done} of ${total}`,
  ready: (time: string) =>
    `Your download is ready. It has everything up to ${time}.`,
  part: (number: number, count: number) => `Part ${number} of ${count}`,
  downloadPart: (number: number, count: number) =>
    `Download part ${number} of ${count}`,
  multiPart: (count: number) =>
    `It comes in ${count} files. ${count === 2 ? "Download both" : "Download each one"}, then open them into the same folder.`,
  megabytes: (amount: string) => `${amount} MB`,
  gigabytes: (amount: string) => `${amount} GB`,
  availableUntil: (time: string) =>
    `Kept until ${time}. Starting a download gives you more time.`,
  todayAt: (time: string) => `today at ${time}`,
  skipped: (count: number) =>
    `${count} ${count === 1 ? "item" : "items"} could not be included. A note inside the download says which and why.`,
  noSpaceAdmin: (provider: string) =>
    `Your download cannot be prepared: ${product} is out of room. Ask ${provider} for more room.`,
});

const chinese = (product: string): AccountExportTranslations => ({
  menuItem: "下载我的全部数据",
  title: "下载我的全部数据",
  description: `${product} 中你的数据副本，包括对话和其中的文件、我的文件、${product} 对你的记忆、定时任务和设置。下载中附有完整清单。`,
  onlyYours:
    "只包含你自己的内容，不含他人的内容，也不含你保存的密码、密钥或连接设置。",
  closeAnytime: "准备可能需要一些时间。你可以关闭后再回来。",
  keepsGoing: "你可以关闭后再回来。准备工作将继续进行。",
  start: "准备我的下载",
  preparing: "正在准备你的下载…",
  stop: "停止准备",
  stopped: "已停止。未生成下载。",
  deleted: "下载已删除。你账户中的内容未被删除。",
  singleFile: "你的下载",
  download: "下载",
  downloaded: "已下载",
  lessThanMB: "小于 1 MB",
  keptWhileDownloading: "文件下载期间会保留此副本。",
  allDownloaded:
    "全部文件已下载。此副本将在几分钟后删除，在此之前可以再次下载任意文件。你账户中的内容不会被删除。",
  whatIsInside: "包含哪些内容",
  deleteNow: "删除此下载",
  deleteFailed: "无法删除此下载。请重试。",
  gone: "之前的下载已删除。你可以重新准备。",
  noSpace: `${product} 的空间不足，无法准备下载。请联系管理员。`,
  failed: "无法准备你的下载。请重试。",
  tryAgain: "重试",
  busy: "正在为其他人准备下载。请几分钟后重试。",
  unavailable: "此处不提供下载全部数据的功能。",
  loadFailed: `${product} 无法检查你的下载。`,
  conversationsProgress: (done: number, total: number) =>
    `对话：${done}/${total}`,
  filesProgress: (done: number, total: number) => `文件：${done}/${total}`,
  ready: (time: string) => `你的下载已准备好，包含截至 ${time} 的所有内容。`,
  part: (number: number, count: number) =>
    `第 ${number} 部分，共 ${count} 部分`,
  downloadPart: (number: number, count: number) =>
    `下载第 ${number} 部分，共 ${count} 部分`,
  multiPart: (count: number) =>
    `共 ${count} 个文件。请全部下载，然后在同一个文件夹中打开。`,
  megabytes: (amount: string) => `${amount} MB`,
  gigabytes: (amount: string) => `${amount} GB`,
  availableUntil: (time: string) =>
    `保留至 ${time}。开始下载后，保留时间会延长。`,
  todayAt: (time: string) => `今天 ${time}`,
  skipped: (count: number) =>
    `有 ${count} 项未能包含在内。下载中的说明列出了这些项目及原因。`,
  noSpaceAdmin: (provider: string) =>
    `${product} 的空间不足，无法准备下载。请联系 ${provider} 增加空间。`,
});

export function accountExportTranslations(
  locale: Locale,
  product: string,
): AccountExportTranslations {
  return (locale === "zh-CN" ? chinese : english)(product);
}

export function useAccountExportCopy(): AccountExportTranslations {
  const { locale, t } = useI18n();
  return accountExportTranslations(locale, t.pages.appName);
}
