import type { NextRequest } from "next/server";

import { proxyMemory } from "./proxy";

export async function GET(request: NextRequest) {
  return proxyMemory(request);
}

export async function DELETE(request: NextRequest) {
  return proxyMemory(request);
}
