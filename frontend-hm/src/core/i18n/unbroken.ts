/** A sign without width, at which no line ends. Chinese has no space to hold. */
const JOINER = "\u2060";
const SPACE = "\u00a0";

/** Dates, each with its month and its day on one line. */
export const wholeDay = (text: string) =>
  text
    .replace(/([a-z]) (\d)/g, `$1${SPACE}$2`)
    .replace(/(\d+)月(\d+)日/g, ["$1", "月", "$2", "日"].join(JOINER));

/** A name on one line, unless it is so long that it can fill one by itself. */
export const wholeName = (name: string) =>
  name.length > 24 ? name : name.replaceAll(" ", SPACE);

/** The same text for whoever gets it outside of the page. */
export const plain = (text: string) =>
  text.replaceAll(SPACE, " ").replaceAll(JOINER, "");
