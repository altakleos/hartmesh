import { afterEach, expect, rs, test } from "@rstest/core";
import sharp from "sharp";

import { GET as icon } from "@/app/app-icons/[[...selector]]/route";
import { GET as manifest } from "@/app/manifest.webmanifest/route";
import {
  DEFAULT_IDENTITY,
  type ProductIdentity,
} from "@/core/product/identity";
import { touchIcon } from "@/core/product/web-app";

afterEach(() => {
  rs.unstubAllGlobals();
});

function readIcon(path: string) {
  return icon(new Request("https://example.test" + path), {
    params: Promise.resolve({ selector: path.split("/").slice(2) }),
  });
}

test("launch uses the workspace and only public display data", async () => {
  const name = 'Sea "☀" ' + "a".repeat(32);
  const fetch = rs.fn(async () =>
    Response.json({
      ...DEFAULT_IDENTITY,
      name,
      product: { ...DEFAULT_IDENTITY.product, name },
    }),
  );
  rs.stubGlobal("fetch", fetch);
  const response = await manifest();
  expect(response.headers.get("Cache-Control")).toBe("no-store");
  expect(response.headers.get("Content-Type")).toBe(
    "application/manifest+json",
  );
  const touch = touchIcon(DEFAULT_IDENTITY)!;
  expect(touch).toMatch(/^\/app-icons\/[a-f0-9]{64}\/180\.png$/);
  expect(await response.json()).toEqual({
    name,
    short_name: name,
    id: "/",
    scope: "/",
    display: "standalone",
    start_url: "/workspace",
    icons: [192, 512].map((size) => ({
      src: touch.replace(/180\.png$/, size + ".png"),
      sizes: size + "x" + size,
      type: "image/png",
      purpose: "any",
    })),
  });
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("bad selectors fail before identity reads", async () => {
  const fetch = rs.fn();
  rs.stubGlobal("fetch", fetch);
  for (const path of ["", "bad/180.png", "a".repeat(64) + "/64.png", "x/y/z"]) {
    const response = await readIcon("/app-icons/" + path);
    expect(response.status).toBe(404);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
  }
  expect(fetch).not.toHaveBeenCalled();
});

test("contradiction cannot advertise a fallback or reuse a cached picture", async () => {
  rs.stubGlobal("fetch", async () => Response.json(DEFAULT_IDENTITY));
  const path = touchIcon(DEFAULT_IDENTITY)!;
  expect((await readIcon(path)).status).toBe(200);
  rs.stubGlobal("fetch", async () =>
    Response.json({ ...DEFAULT_IDENTITY, name: "Other" }),
  );
  expect((await manifest()).status).toBe(503);
  expect((await readIcon(path)).status).toBe(503);
  expect(touchIcon(null)).toBeUndefined();
});

function select(bytes: Buffer) {
  const identity: ProductIdentity = {
    ...DEFAULT_IDENTITY,
    mode: "pack",
    provider: null,
    product: {
      name: DEFAULT_IDENTITY.name,
      logo: null,
      logo_on_dark: null,
      browser_icon: "data:image/png;base64," + bytes.toString("base64"),
    },
  };
  rs.stubGlobal("fetch", async () => Response.json(identity));
  return touchIcon(identity)!;
}

async function pixels(path: string, size: number) {
  const response = await readIcon(path.replace(/180\.png$/, size + ".png"));
  expect(response.status).toBe(200);
  expect(response.headers.get("Content-Type")).toBe("image/png");
  const bytes = Buffer.from(await response.arrayBuffer());
  for (
    let offset = 8;
    offset < bytes.length;
    offset += 12 + bytes.readUInt32BE(offset)
  ) {
    expect(["IHDR", "IDAT", "IEND"]).toContain(
      bytes.toString("latin1", offset + 4, offset + 8),
    );
  }
  const { data, info } = await sharp(bytes)
    .ensureAlpha()
    .raw()
    .toBuffer({ resolveWithObject: true });
  expect([info.width, info.height]).toEqual([size, size]);
  return (x: number, y: number) => {
    const i =
      (Math.floor((size * y) / 32) * size + Math.floor((size * x) / 32)) * 4;
    return [...data.subarray(i, i + 4)];
  };
}

const teal = [11, 93, 94, 255];
const white = [255, 255, 255, 255];

test("default images draw the same mesh at each output resolution", async () => {
  rs.stubGlobal("fetch", async () => Response.json(DEFAULT_IDENTITY));
  for (const size of [180, 192, 512]) {
    const pixel = await pixels(touchIcon(DEFAULT_IDENTITY)!, size);
    expect(pixel(0, 0)).toEqual(teal);
    expect(pixel(16, 16)).toEqual(teal);
    for (const position of [12, 20]) {
      expect(pixel(16, position)).toEqual(white);
      expect(pixel(position, 16)).toEqual(white);
      expect(pixel(position, 7)).toEqual(white);
      expect(pixel(25, position)).toEqual(white);
    }
  }
});

test("only the touch image gets an opaque contrasting ground", async () => {
  let previous = touchIcon(DEFAULT_IDENTITY)!;
  for (const [size, colour, background] of [
    [32, 255, teal],
    [256, 0, white],
  ] as const) {
    const raw = Buffer.alloc(size * size * 4);
    for (let i = 0; i < (size * size) / 4; i++) {
      raw.set([colour, colour, colour, 255], i * 4);
    }
    const current = select(
      await sharp(raw, { raw: { width: size, height: size, channels: 4 } })
        .png()
        .toBuffer(),
    );
    expect((await readIcon(previous)).status).toBe(404);
    for (const target of [180, 192, 512]) {
      const pixel = await pixels(current, target);
      expect(pixel(24, 2)).toEqual([colour, colour, colour, 255]);
      if (target === 180) expect(pixel(2, 24)).toEqual(background);
      else expect(pixel(2, 24)[3]).toBe(0);
    }
    previous = current;
  }
});

test("render errors are generic and do not replace a declared image", async () => {
  const valid = await sharp({
    create: { width: 32, height: 32, channels: 4, background: "#777" },
  })
    .png()
    .toBuffer();
  for (const bytes of [
    Buffer.from("broken"),
    Buffer.alloc(256 * 1024 + 1),
    ...[31, 257].map((size) => {
      const copy = Buffer.from(valid);
      copy.writeUInt32BE(size, 16);
      copy.writeUInt32BE(size, 20);
      return copy;
    }),
    Buffer.concat([
      valid.subarray(0, 33),
      Buffer.from("000000006163544c00000000", "hex"),
      valid.subarray(33),
    ]),
  ]) {
    const response = await readIcon(select(bytes));
    expect(response.status).toBe(503);
    expect(response.headers.get("Cache-Control")).toBe("no-store");
    expect(await response.text()).toBe("");
  }
  expect((await readIcon(select(valid))).status).toBe(200);
});
