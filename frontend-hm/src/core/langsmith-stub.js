/**
 * Stands in for the `langsmith` tracing client in browser bundles only
 * (`turbopack.resolveAlias` in next.config.js). `@langchain/core` imports it
 * beside its message classes, which is all the browser uses. The browser never
 * traces, so the two questions answer no and anything that would trace throws.
 */

function unavailable(name) {
  throw new Error(`langsmith is not part of the browser bundle: ${name}`);
}

export class Client {
  constructor() {
    unavailable("Client");
  }
}

export class RunTree {
  constructor() {
    unavailable("RunTree");
  }
}

export function getCurrentRunTree() {
  return unavailable("getCurrentRunTree");
}

export function getDefaultProjectName() {
  return unavailable("getDefaultProjectName");
}

export function convertToDottedOrderFormat() {
  return unavailable("convertToDottedOrderFormat");
}

export function isRunTree() {
  return false;
}

export function isTraceableFunction() {
  return false;
}
