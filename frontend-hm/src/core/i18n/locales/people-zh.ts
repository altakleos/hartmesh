import type { PeopleCopy } from "./people-en";

/** A name in Latin letters stands apart from the Chinese around it. */
const spaced = (who: string) =>
  /^[\p{Script=Han}]/u.test(who) ? who : ` ${who} `;

const all = (m: number) => (m === 1 ? "唯一的席位" : `全部 ${m} 个席位`);

export const peopleZh: PeopleCopy = {
  seats: (n, m) => `已使用 ${n} 个席位，共 ${m} 个`,
  people: (n) => `${n} 人`,
  company: "同事首次使用公司账号登录时会自动获得账号，之后会显示在这里。",
  full: (m, provider) =>
    `${all(m)}${m === 1 ? "已被使用" : "均已使用"}。请联系 ${provider} 增加席位，或删除已离职人员的账号。`,
  fullCompany: (m, provider) =>
    `${all(m)}${m === 1 ? "已被使用" : "均已使用"}，新同事无法登录。请联系 ${provider} 增加席位，或删除已离职人员的账号。`,
  overOne: (n) =>
    `${n} 个账号，1 个席位。每个账号占用一个席位，超过席位数的账号可以继续对话，但无法使用文件。`,
  find: "查找人员",
  nobody: "没有匹配的姓名或地址。",
  alone: "目前只有你。",
  failed: "无法加载人员列表。",
  stillFailed: "仍然无法加载人员列表。",
  retry: "重试",
  administrator: "管理员",
  details: "详情",
  detailsOf: (full) => `详情：${full}`,
  done: "完成",
  row: {
    waiting: "尚未登录",
    you: "你",
    silent: (date) => `上次登录：${date}`,
    off: "已停用",
    stopping: "已停用 · 正在停止其工作",
    unconfirmed: "已停用 · 可能仍有工作在运行",
    barred: "无法登录",
  },
  who: { you: "你", gone: "一位管理员" },
  facts: {
    waiting: "尚未登录。",
    barred: "无法登录。",
    lastSignIn: (when) => `上次登录：${when}。`,
    synths: (shared, own) =>
      shared && own
        ? `拥有 ${shared} 个共享 Synth 和 ${own} 个私有 Synth。`
        : shared
          ? `拥有 ${shared} 个共享 Synth。`
          : `拥有 ${own} 个私有 Synth。`,
    firstSignIn: (date) => `首次登录：${date}。`,
    added: (who, date) => `由${spaced(who)}于 ${date} 添加。`,
    here: (date) => `${date} 加入。`,
    letIn: (who, date) => `由${spaced(who)}于 ${date} 重新允许登录。`,
    turnedOff: (who, date) => `由${spaced(who)}于 ${date} 停用。`,
    turnedOn: (who, date) => `由${spaced(who)}于 ${date} 重新启用。`,
    kept: "所有内容都会保留，席位仍被占用。",
    stillFull: (m) => `${all(m)}仍在使用中。`,
    byProvider: (provider) =>
      `管理员，由 ${provider} 设定。只有 ${provider} 可以更改。`,
  },
  work: {
    stopping: (name) => `正在停止 ${name} 的工作…`,
    canClose: (name) => `${name} 已无法登录。你可以关闭此窗口。`,
    unconfirmed: "可能仍有工作在运行。",
    didNotStop: (name) => `${name} 已无法登录，但其启动的某项工作没有停止。`,
    again: "仍未停止。请过几分钟再试。",
  },
  owners: {
    needed: (n) => `${n} 个共享 Synth 需要新的所有者。`,
    keepWorking: () => "共享对象仍可继续使用它们。",
    choose: "选择",
  },
  self: {
    only: "你不能停用自己的账号。",
    others: "你不能停用自己的账号，其他管理员可以。",
    account: "你的账号",
  },
  off: {
    button: "停用账号",
    title: (full) => `停用 ${full} 的账号？`,
    signedOut: (name) =>
      `${name} 会被退出登录，且无法再登录。为 ${name} 运行的工作会停止。`,
    kept: "所有内容都会保留，席位仍被占用。你可以随时重新启用。",
    synths: (name, n) =>
      `${name} 拥有 ${n} 个共享 Synth，之后需要为它们指定新的所有者。`,
    closeAt: (name, signIn) =>
      `如果 ${name} 已离职，请同时关闭其在 ${signIn} 的账号。`,
    closeCompany: (name) => `如果 ${name} 已离职，请同时关闭其公司账号。`,
    confirm: "停用",
  },
  on: "重新启用",
  refused: {
    off: "无法停用此账号，请重试。",
    on: "无法启用此账号，请重试。",
    unsaved: "未能保存。请检查网络连接后重试。",
    lastAdministrator: (full) => `${full} 是唯一的管理员，因此无法停用此账号。`,
  },
};
