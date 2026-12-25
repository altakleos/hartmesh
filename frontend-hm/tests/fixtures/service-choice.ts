import type { ServiceChoices } from "@/core/connections/types";

/** The words an invented service brings for how far its account may be used. */
export const choiceWords: ServiceChoices = {
  note: {
    en: "{service} asks for everything at once.",
    zh: "{service} 会一次请求全部权限。",
  },
  without: {
    name: { en: "Look only", zh: "只看" },
    text: {
      en: "Reads {service} and prepares orders. A person places them.",
      zh: "读取 {service} 并准备订单，由人来提交。",
    },
  },
  with: {
    name: { en: "May also order", zh: "也可以下单" },
    text: { en: "Places orders, too.", zh: "也会提交订单。" },
  },
};
