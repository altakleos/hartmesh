import { describe, expect, test } from "@rstest/core";

import { findSuggestionTemplatePlaceholder } from "@/core/suggestions/placeholders";

describe("findSuggestionTemplatePlaceholder", () => {
  test("finds Chinese [主题] and returns correct range", () => {
    const result = findSuggestionTemplatePlaceholder(
      "深入浅出的研究一下[主题]，并总结发现。",
    );
    expect(result).toEqual({ start: 9, end: 13 });
  });

  test("finds English [topic] and returns correct range", () => {
    const result = findSuggestionTemplatePlaceholder(
      "Write a blog post about the latest trends on [topic]",
    );
    expect(result).toEqual({ start: 45, end: 52 });
  });

  test("finds Chinese [来源] placeholder", () => {
    const result =
      findSuggestionTemplatePlaceholder("从[来源]收集数据并创建报告。");
    expect(result).not.toBeNull();
  });

  test("finds English [source] placeholder", () => {
    const result = findSuggestionTemplatePlaceholder(
      "Collect data from [source] and create a report.",
    );
    expect(result).not.toBeNull();
  });

  test("allows literal labels, Markdown links and quoted suggestions", () => {
    for (const text of [
      "[topic]",
      "Use [TOPIC] and [source] as column headings.",
      "See [source](https://example.com) for details.",
      "解释[主题]和[来源]的区别。",
      'Translate "Create a video about [topic]" into Spanish.',
      "Collect data from [source](https://example.com) and create a report.",
    ]) {
      expect(findSuggestionTemplatePlaceholder(text)).toBeNull();
    }
  });

  test("selects the unfinished suggestion appended after literal labels", () => {
    const text =
      "Keep [topic] as a heading.\r\n  Collect data from [Source] and create a report.  ";
    const start = text.indexOf("[Source]");
    expect(findSuggestionTemplatePlaceholder(text)).toEqual({
      start,
      end: start + "[Source]".length,
    });
  });

  test("keeps the guard when a skill prefixes an unfinished prompt", () => {
    const text =
      "/data-analysis Collect data from [source] and create a report.";
    const start = text.indexOf("[source]");
    expect(findSuggestionTemplatePlaceholder(text)).toEqual({
      start,
      end: start + "[source]".length,
    });
    expect(
      findSuggestionTemplatePlaceholder("/data-analysis Look up [source]"),
    ).toBeNull();
  });

  test("recognizes the remaining suggestion prompts in either language", () => {
    for (const text of [
      "Conduct a deep dive research on [topic], and summarize the findings.",
      "Learn about [topic] and create a tutorial.",
      "Create a webpage about [topic]",
      "Create an image about [topic]",
      "Create a video about [topic]",
      "撰写一篇关于[主题]的博客文章",
      "学习关于[主题]并创建教程。",
      "生成一个关于[主题]的网页",
      "生成一个关于[主题]的图片",
      "生成一个关于[主题]的视频",
    ]) {
      const field = findSuggestionTemplatePlaceholder(text);
      expect(field && text.slice(field.start, field.end)).toBe(
        text.includes("[topic]") ? "[topic]" : "[主题]",
      );
    }
  });

  test("returns null for normal text without brackets", () => {
    expect(
      findSuggestionTemplatePlaceholder("研究一下2025年最流行的Python框架"),
    ).toBeNull();
  });

  test("returns null for text with unrelated brackets", () => {
    expect(
      findSuggestionTemplatePlaceholder("check [this link] for details"),
    ).toBeNull();
  });

  test("returns null for empty text", () => {
    expect(findSuggestionTemplatePlaceholder("")).toBeNull();
  });

  test("detects placeholder case-insensitively for English", () => {
    expect(
      findSuggestionTemplatePlaceholder("Research [Topic] deeply"),
    ).not.toBeNull();
    expect(
      findSuggestionTemplatePlaceholder("Research [TOPIC] deeply"),
    ).not.toBeNull();
  });
});
