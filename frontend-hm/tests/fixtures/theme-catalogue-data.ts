import type { ThemeCatalogue, NamedTheme } from "@/core/appearance/themes";

import shipped from "../../src/core/appearance/themes.json" with { type: "json" };

const current = shipped.themes[0] as NamedTheme;
const calm = [
  "Birch ash",
  "Warm morning",
  "Lemon cream",
  "Violet dusk",
  "Moss grey",
  "Early frost",
  "Plaster rose",
  "River sand",
  "Heather grey",
  "Sun room",
  "Soft winter sunlight at the edge of the open landscape",
  "Quiet study",
];
const ocean = [
  "Sea glass",
  "River sky",
  "Bright pool",
  "Silver shallows",
  "Open bay",
  "Morning water",
  "Bay stone",
  "Bright water",
  "Cloud tide",
  "Surf mist",
  "Sheltered beach",
  "Grey ocean under an evening sky",
  "Tide path",
];

function set(
  id: string,
  name: string,
  category: string,
  accent: string,
): NamedTheme {
  return {
    id,
    name: { "en-US": name, "zh-CN": "测试主题 " + id },
    category,
    versions: {
      light: {
        ground: "light",
        colours: { ...current.versions.light.colours, action: accent },
      },
      dark: {
        ground: "dark",
        colours: { ...current.versions.dark.colours, action: "#acc3ec" },
      },
    },
  };
}

const night = set("night-shift", "Night shift", "night", "#334173");
night.versions.light = night.versions.dark;
const result: ThemeCatalogue = {
  categories: [
    ...shipped.categories,
    { id: "ocean", name: { "en-US": "Ocean", "zh-CN": "海洋" } },
    { id: "night", name: { "en-US": "Night", "zh-CN": "夜间" } },
  ],
  themes: [
    current,
    ...calm.map((name, index) => set("calm-" + index, name, "calm", "#5c3761")),
    ...ocean.map((name, index) =>
      set("ocean-" + index, name, "ocean", "#334173"),
    ),
    night,
  ],
};
export default result;
