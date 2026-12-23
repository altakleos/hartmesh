import type { SynthStartCopy } from "./synth-start-en";

export const synthStartZh: SynthStartCopy = {
  synth: "Synth",
  instructions: "职责说明",
  readRest: "阅读全文或修改",
  sentence: {
    added: "它的职责说明现在以这句话开头，让它不把私事说出去：",
    quoted: (sentence) => `“${sentence}”`,
    canSlip: "它仍有可能说漏。不能让同事知道的事，请不要告诉它。",
    takeOut: "去掉这句话",
    missing: "它的职责说明没有写明哪些内容不外传。",
    add: "添加一句说明",
  },
  cannotSee: "它看不到你自己的文件或邮件，只能看到公司共享中的内容。",
  worksBest: (needs) => `这项工作最好配合：${needs}。`,
  keptOpen: "在此页面关闭之前，你输入的内容会保留在这里。",
  copy: {
    title: (name) => `${name} 的共享副本`,
    who: "你和你选择的同事可以使用这个副本。他们无法打开你的对话，但它可能会把你告诉它的内容告诉他们。",
    what: (name) =>
      `只复制职责说明和这项工作的需求。${name} 会保留自己的记忆、文件、对话和连接，并且仍然只属于你。`,
    readable: "你的同事可以阅读。请去掉只给你自己看的内容。",
    named: (name) => `${name}（共享）`,
    onlyPrivate: "只能复制私有 Synth。",
  },
};
