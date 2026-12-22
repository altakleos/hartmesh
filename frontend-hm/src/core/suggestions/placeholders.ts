import { parseSlashSkillReference } from "@/core/skills/slash";

export const SUGGESTION_TEMPLATE_PLACEHOLDER_PATTERN =
  /\[(?:主题|来源|topic|source)\]/i;

// This composer has no template picker or field metadata. Recognize only
// known unfinished prompts, never a bracketed word alone.
const unfinishedPrompts = new Set(
  [
    "Research [topic] deeply",
    "Write a blog post about the latest trends on [topic]",
    "Conduct a deep dive research on [topic], and summarize the findings.",
    "Collect data from [source] and create a report.",
    "Learn about [topic] and create a tutorial.",
    "Create a webpage about [topic]",
    "Create an image about [topic]",
    "Create a video about [topic]",
    "撰写一篇关于[主题]的博客文章",
    "深入浅出的研究一下[主题]，并总结发现。",
    "从[来源]收集数据并创建报告。",
    "学习关于[主题]并创建教程。",
    "生成一个关于[主题]的网页",
    "生成一个关于[主题]的图片",
    "生成一个关于[主题]的视频",
  ].map((prompt) => prompt.toLowerCase()),
);

export function findSuggestionTemplatePlaceholder(
  text: string,
): { start: number; end: number } | null {
  // Follow-ups can be appended to a draft on a new line. Keep offsets
  // in the original text so the composer selects the right field.
  for (const line of text.matchAll(/[^\r\n]+/g)) {
    const field = SUGGESTION_TEMPLATE_PLACEHOLDER_PATTERN.exec(line[0]);
    if (!field) continue;

    const skill = line.index === 0 ? parseSlashSkillReference(line[0]) : null;
    const prompt = skill?.remainingText ?? line[0];
    if (unfinishedPrompts.has(prompt.trim().toLowerCase())) {
      const start = line.index + field.index;
      return { start, end: start + field[0].length };
    }
  }
  return null;
}
