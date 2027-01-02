import sharp from "sharp";

import { ground, mark } from "./web-app";

type IconSize = 180 | 192 | 512;
const signature = Buffer.from("89504e470d0a1a0a", "hex");

// Inspect the frame before decoding. Drop ancillary data (including compressed
// profiles and text) on input and any resolution metadata on output.
function staticPng(bytes: Buffer) {
  if (!bytes.subarray(0, 8).equals(signature)) throw new Error("Expected PNG");
  const chunks: Buffer[] = [signature];
  for (let offset = 8; offset + 12 <= bytes.length; ) {
    const end = offset + 12 + bytes.readUInt32BE(offset);
    const kind = bytes.toString("latin1", offset + 4, offset + 8);
    if (offset === 8 && (kind !== "IHDR" || end !== 33)) {
      throw new Error("Missing PNG header");
    }
    if (
      end > bytes.length ||
      kind === "acTL" ||
      kind === "fcTL" ||
      kind === "fdAT"
    ) {
      throw new Error("Expected a static PNG");
    }
    if (
      kind === "IHDR" ||
      kind === "PLTE" ||
      kind === "tRNS" ||
      kind === "IDAT" ||
      kind === "IEND"
    ) {
      chunks.push(bytes.subarray(offset, end));
    }
    if (kind === "IEND" && end === bytes.length) return Buffer.concat(chunks);
    offset = end;
  }
  throw new Error("Incomplete PNG");
}

const linear = Array.from({ length: 256 }, (_, i) => {
  const c = i / 255;
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
});

function luminance(r: number, g: number, b: number) {
  return 0.2126 * linear[r]! + 0.7152 * linear[g]! + 0.0722 * linear[b]!;
}

function touchGround(pixels: Buffer) {
  const teal = luminance(11, 93, 94) + 0.05;
  let difference = 0;
  for (let i = 0; i < pixels.length; i += 4) {
    const l = luminance(pixels[i]!, pixels[i + 1]!, pixels[i + 2]!) + 0.05;
    const onTeal = Math.max(l, teal) / Math.min(l, teal);
    difference += pixels[i + 3]! * (onTeal - 1.05 / l);
  }
  return difference > 0 ? ground : "#ffffff";
}

async function render(source: string | null, size: IconSize) {
  if (source === null) {
    return staticPng(
      await sharp(Buffer.from(mark(size)))
        .png()
        .toBuffer(),
    );
  }
  const bytes = Buffer.from(
    source.slice("data:image/png;base64,".length),
    "base64",
  );
  if (bytes.length > 256 * 1024) throw new Error("Oversized icon");
  const png = staticPng(bytes);
  const width = png.readUInt32BE(16);
  if (width < 32 || width > 256 || width !== png.readUInt32BE(20)) {
    throw new Error("Invalid icon dimensions");
  }
  const image = sharp(png, { limitInputPixels: 256 * 256, failOn: "warning" });
  if (size === 180) {
    const rgba = await image
      .clone()
      .toColourspace("srgb")
      .ensureAlpha()
      .raw()
      .toBuffer();
    image.flatten({ background: touchGround(rgba) });
  }
  return staticPng(
    await image.resize(size, size, { kernel: "lanczos3" }).png().toBuffer(),
  );
}

// Share concurrent renders and retain at most three pictures. Callers first
// compare the URL with the identity read for the current request.
const pictures = new Map<
  IconSize,
  { source: string | null; bytes: Promise<Buffer> }
>();
export function renderIcon(source: string | null, size: IconSize) {
  const entry = pictures.get(size);
  if (entry?.source === source) return entry.bytes;
  const bytes = render(source, size).catch((error: unknown) => {
    if (pictures.get(size)?.bytes === bytes) pictures.delete(size);
    throw error;
  });
  pictures.set(size, { source, bytes });
  return bytes;
}
