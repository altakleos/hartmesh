// Generate an isolated test build with more than one selectable theme.
import { mkdir, readFile, writeFile } from "node:fs/promises";

const read = async (path) => JSON.parse(await readFile(path, "utf8"));
const data = await read("src/core/appearance/themes.json");
const answers = await read(
  process.argv[2] ?? "../backend/tests/fixtures/theme_responses.json",
);
const endpoint = "/api/v1/themes";
const label = ({ en, zh }) => ({ "en-US": en, "zh-CN": zh });
for (const category of answers[endpoint].categories) {
  data.categories.push({ id: category.id, name: label(category.name) });
  for (const { id } of category.themes) {
    const theme = answers[endpoint + "/" + id];
    const versions = {};
    for (const mode of ["light", "dark"]) {
      const ground = theme.versions[mode] ? mode : "dark";
      versions[mode] = { ground, colours: theme.versions[ground].colours };
    }
    data.themes.push({
      id,
      category: theme.category,
      name: label(theme.name),
      versions,
    });
  }
}
await mkdir(".hartmesh-test", { recursive: true });
await writeFile(
  ".hartmesh-test/samples.ts",
  "export default " + JSON.stringify(data) + ";\n",
);
await writeFile(
  ".hartmesh-test/appearance.json",
  JSON.stringify({
    extends: "../tsconfig.build.json",
    compilerOptions: {
      baseUrl: ".",
      paths: {
        "@/*": ["../src/*"],
        "@/core/appearance/theme-catalogue-data": ["./samples.ts"],
      },
    },
  }),
);
