import type { JobServicesCopy } from "./job-services-en";

export const jobServicesZh: JobServicesCopy = {
  connect: "连接",
  setUp: "设置",
  loadFailed: "无法加载这项工作需要的服务。",
  mentioned: "你提到了它。",
  withoutIt: "不使用它时，请粘贴或附上它需要的内容。",
  uses: "它使用 {account}，而且仅在你给它发消息时使用。",
  usesNameless: "它使用你的账号，而且仅在你给它发消息时使用。",
  colleagues:
    "同事无法使用你的账号，但 {name} 可能会把在其中看到的内容告诉他们。",
  off: "你的账号 {account} 已连接。在这里开启后，{name} 才能使用它。",
  offNameless: "你的账号已连接。在这里开启后，{name} 才能使用它。",
  everything: "它可以使用 {service} 提供的所有功能。",
  ask: "你的公司尚未开启此服务。请联系管理员。",
  setUpFirst: "你的公司尚未设置此服务。只需为所有人设置一次。",
  question: {
    title: "连接 {service}",
    go: "你将前往 {vendor} 登录，并允许 {product} 使用你的账号，然后回到这里。",
    provider:
      "{vendor} 会显示 {provider} 的名称，它是为你运行 {product} 的公司。",
    then: "之后，{name} 只会在你给它发消息时使用你的 {service}。你可以在它的设置中关闭。",
    limit:
      "选择“{choice}”后，{product} 不会让 {name} 执行更多操作。你自己的对话仍然可以。",
    switchesOn:
      "作为管理员，你也会在此为公司开启 {service}：之后同事可以连接他们自己的账号。其他人无法使用你的账号。",
    next: "前往 {vendor}",
  },
  back: {
    on: "已使用 {account} 连接 {service}。从你的下一条消息开始，{name} 就可以使用它。",
    onNameless: "已连接 {service}。从你的下一条消息开始，{name} 就可以使用它。",
    notOn: "已使用 {account} 连接 {service}。尚未为任何 Synth 开启。",
    notOnNameless: "已连接 {service}。尚未为任何 Synth 开启。",
    nothing: "{service} 未连接。没有任何更改。",
  },
};
