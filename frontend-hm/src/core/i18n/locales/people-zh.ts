import type { PeopleCopy } from "./people-en";

/** A name in Latin letters stands apart from the Chinese around it. */
const spaced = (who: string) =>
  /^[\p{Script=Han}]/u.test(who) ? who : ` ${who} `;

const all = (m: number) => (m === 1 ? "唯一的席位" : `全部 ${m} 个席位`);

const staysTaken = (seats: boolean) => (seats ? "，席位仍被占用" : "");

export const peopleZh: PeopleCopy = {
  seats: (n, m) => `已使用 ${n} 个席位，共 ${m} 个`,
  people: (n) => `${n} 人`,
  company: "同事首次使用公司账号登录时会自动获得账号，之后会显示在这里。",
  full: (m, provider) =>
    `${all(m)}${m === 1 ? "已被使用" : "均已使用"}。请联系 ${provider} 增加席位，或自行删除已离职人员的账号。`,
  fullCompany: (m, provider) =>
    `${all(m)}${m === 1 ? "已被使用" : "均已使用"}，新同事无法登录。请联系 ${provider} 增加席位，或自行删除已离职人员的账号。`,
  overOne: (n) =>
    `${n} 个账号，1 个席位。每个账号占用一个席位，超过席位数的账号可以继续对话，但无法使用文件。`,
  find: "查找人员",
  nobody: "没有匹配的姓名或邮箱地址。",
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
    linkOpen: "新链接尚未使用",
    linkOver: "链接已过期",
    you: "你",
    silent: (date) => `上次登录：${date}`,
    off: "已停用",
    stopping: "已停用 · 正在停止运行中的工作",
    unconfirmed: "已停用 · 可能仍有工作在运行",
    barred: "无法登录",
  },
  who: { you: "你", gone: "一位管理员" },
  facts: {
    waiting: "尚未登录。",
    firstOpen: (date) => `尚未登录。链接有效期至 ${date}。`,
    // A day ends in 日 and stands close to what follows it.
    firstOver: (date) => `尚未登录。链接已于 ${date}过期。`,
    newOpen: (date) => `新链接尚未使用，有效期至 ${date}。`,
    newOver: (date) => `新链接已于 ${date}过期。旧密码已失效。`,
    linkOver: "该链接已失效，请生成新链接。",
    linkBy: (who, date) => `${spaced(who).trimStart()}于 ${date}生成了新链接。`,
    barred: (seats) =>
      `无法登录。这里现在使用公司账号登录，而此账号只有密码。${seats ? "它仍占用一个席位。" : ""}`,
    lastSignIn: (when) => `上次登录：${when}。`,
    synths: (shared, own) =>
      shared && own
        ? `拥有 ${shared} 个共享 Synth 和 ${own} 个私有 Synth。`
        : shared
          ? `拥有 ${shared} 个共享 Synth。`
          : `拥有 ${own} 个私有 Synth。`,
    firstSignIn: (date) => `首次登录：${date}。`,
    added: (who, date) => `由${spaced(who)}于 ${date}添加。`,
    here: (date) => `${date}加入。`,
    letIn: (who, date) => `由${spaced(who)}于 ${date}重新允许登录。`,
    turnedOff: (who, date) => `由${spaced(who)}于 ${date}停用。`,
    turnedOn: (who, date) => `由${spaced(who)}于 ${date}重新启用。`,
    kept: (seats) => `所有内容都会保留${staysTaken(seats)}。`,
    stillFull: (m) => `${all(m)}仍在使用中。`,
    byProvider: (provider) =>
      `管理员，由 ${provider} 设定。只有 ${provider} 可以更改。`,
  },
  work: {
    stopping: (name) => `正在停止为 ${name} 运行的工作…`,
    canClose: (name) => `${name} 已无法登录。你可以关闭此窗口。`,
    unconfirmed: "可能仍有工作在运行。",
    didNotStop: (name) => `${name} 已无法登录，但其启动的某项工作没有停止。`,
    again: "仍未停止。请过几分钟再试。",
  },
  owners: {
    needed: (n) => `${n} 个共享 Synth 需要新的所有者。`,
    keepWorking: () => "已共享的同事仍可继续使用它们。",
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
      `${name} 会在所有设备上退出登录，且无法再登录。为 ${name} 运行的工作会停止。`,
    kept: (seats) =>
      `所有内容都会保留${staysTaken(seats)}。你可以随时重新启用。${seats ? "如需释放席位，请之后再删除该账号。" : ""}`,
    synths: (name, n) =>
      `${name} 拥有 ${n} 个共享 Synth，之后需要为它们指定新的所有者。`,
    closeAt: (name, signIn) =>
      `如果 ${name} 已离职，请同时关闭其在 ${signIn} 的账号。`,
    closeCompany: (name) => `如果 ${name} 已离职，请同时关闭其公司账号。`,
    confirm: "停用",
  },
  on: "重新启用",
  add: {
    title: "添加人员",
    email: "对方的邮箱地址",
    nameHint: "选填。便于在列表中区分，之后可以更改。",
    confirm: "添加",
    pending: "正在添加…",
    empty: "请输入对方的邮箱地址。",
    noAddress: "这不是有效的邮箱地址。",
    here: (address) => `${address} 已有账号。`,
    off: (full) =>
      `${full ? `${full} 的账号已停用。` : "该账号已停用。"}请直接重新启用。`,
  },
  name: {
    label: "姓名",
    change: "更改姓名",
    add: "添加姓名",
    hint: "这里的所有人都能看到此姓名。",
    confirm: "保存",
  },
  link: {
    button: "生成新链接",
    spoken: (full) => `为 ${full} 生成新链接`,
    title: (full) => `为 ${full} 生成新链接？`,
    explains: (name) =>
      `${name} 当前的密码会立即失效，${name} 也会在所有设备上退出登录。之后请将新链接发给 ${name}。`,
    confirm: "生成新链接",
    administrator: (name) => `${name} 是管理员，因此需要输入你自己的密码。`,
    ownPassword: "你自己的密码",
  },
  delete: {
    button: "删除账号",
    title: (full) => `删除 ${full} 的账号？`,
    goes: (name, seats) =>
      `这会${seats ? "释放席位，并" : ""}删除 ${name} 的文件、对话、私有 Synth 和连接。`,
    forGood: "此操作无法撤销。",
    stays: (name) =>
      `共享 Synth、仍有其他人参与的对话，以及 ${name} 与所有人共享的文件会保留。`,
    confirm: "删除账号和文件",
    unused: (name) => `${name} 从未登录，因此不会丢失任何内容。`,
    linkStops: (name) => `为 ${name} 生成的链接会失效。`,
    unusedCompany: (name) =>
      `${name} 尚未登录，因此不会丢失任何内容。删除后，${name} 将无法登录。`,
    done: (full, free) =>
      `${full} 的账号和文件已删除${free ? "，席位已释放" : ""}。`,
    doneUnused: (full) => `${full} 的账号已删除。`,
  },
  role: {
    make: "设为管理员",
    back: "取消管理员身份",
    makeTitle: (full) => `将 ${full} 设为管理员？`,
    can: (passwords) =>
      `管理员可以添加人员、${passwords ? "生成新链接、" : ""}停用和删除账号，并更改公司设置。`,
    cannot:
      "管理员使用自己的账号时，无法打开任何人的私有 Synth，也无法打开未共享的对话和文件。",
    backTitle: (full) => `取消 ${full} 的管理员身份？`,
    keeps: (name) =>
      `${name} 会保留自己的所有内容，但不能再管理人员或公司设置。`,
    madeBy: (who, date) =>
      `管理员，由${date ? `${spaced(who)}于 ${date}` : spaced(who).trimEnd()}设定。`,
    start: "从一开始就是管理员。",
    is: "管理员。",
    claim: (provider) => `由 ${provider} 决定谁是管理员。`,
    limit: (provider, name) => `${provider} 已设定 ${name} 不能成为管理员。`,
    only: (provider) =>
      `你是唯一的管理员。${
        provider ? `如果忘记密码，只有 ${provider} 可以帮助你重新登录。` : ""
      }请再设一位管理员。`,
    last: (full) => `${full} 是唯一的管理员。请先将其他人设为管理员。`,
    failed: "未能更改，请重试。",
  },
  deleted: {
    group: (n) => `已删除（${n}）`,
    on: (date) => `删除于 ${date}`,
  },
  letIn: {
    button: "重新允许登录",
    spoken: (full) => `重新允许 ${full} 登录`,
    title: (full) => `重新允许 ${full} 登录？`,
    explains: (name, seats) =>
      `之后 ${name} 可以使用公司账号登录，并从一个空账号开始。${seats ? "这会占用一个席位。" : ""}`,
    done: (full) => `${full} 可以重新登录了。`,
    taken: (address) => `${address} 现在属于另一个账号。`,
  },
  close: "关闭",
  message: {
    explains: (product) =>
      `请自行将此消息发给新同事，例如通过聊天应用。${product} 不会发送电子邮件。`,
    text: (product, address, button) =>
      `${product} 是我们工作用的 AI 助手。请打开\n\n${address}\n\n然后${
        button ? `点击“${button}”` : "使用公司账号登录"
      }。请使用你的工作账号，不要使用私人账号。`,
    titleFor: (name) => `发给 ${name} 的消息`,
    explainsFor: (name, product) =>
      `请自行将此消息发给 ${name}，例如通过聊天应用或短信。${product} 不会发送电子邮件。`,
    withLink: (of) =>
      `${of.name ? `${of.name}，` : ""}你好！${
        of.kind === "first"
          ? `${of.product} 是我们工作用的 AI 助手。请在这里设置你的密码：`
          : `这是你的 ${of.product} 新链接。请在这里设置新密码：`
      }\n\n${of.link}\n\n此链接仅供你本人使用，有效期至 ${of.date}。\n之后请在 ${of.address} 使用 ${of.email} 登录。`,
    onlyNow: "此链接只在现在显示。如果丢失，请生成新链接。",
    another: "之前发送的链接已失效。",
    send: "发送…",
    copy: "复制消息",
    copied: "已复制",
  },
  returned: {
    title: "你的账号已重新启用。",
    schedules: (n) => `${n} 个定时任务`,
    connections: (n) => `${n} 个连接`,
    work: (things) => `以下内容已恢复：${things.join("、")}。`,
    ok: "知道了",
  },
  refused: {
    off: "无法停用此账号，请重试。",
    on: "无法启用此账号，请重试。",
    delete: "无法删除此账号。没有丢失任何内容，请重试。",
    letIn: (full) => `无法重新允许 ${full} 登录，请重试。`,
    add: "无法添加此人员，请重试。",
    name: "无法保存姓名，请重试。",
    nameIsAddress: "姓名不能是邮箱地址。",
    link: "无法生成链接，请重试。",
    ownPassword: "这不是你的密码。",
    date: "此设备的日期不正确。请更正后重试。",
    unseen: "新链接已生成，但未能送达此处。请再生成一个。",
    unsaved: "未能保存。请检查网络连接后重试。",
    lastAdministrator: (full) => `${full} 是唯一的管理员，因此无法停用此账号。`,
  },
};
