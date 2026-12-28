declare module "node:test" {
  export default function test(name: string, fn: () => void | Promise<void>): void;
}
declare module "node:assert/strict" {
  const assert: {
    equal(actual: unknown, expected: unknown, message?: string): void;
    deepEqual(actual: unknown, expected: unknown, message?: string): void;
    ok(value: unknown, message?: string): asserts value;
    throws(fn: () => unknown, error?: unknown, message?: string): void;
  };
  export default assert;
}
declare module "node:fs" {
  export function readFileSync(path: string | URL): Uint8Array;
  export function readFileSync(path: string | URL, encoding: "utf-8"): string;
  export function writeFileSync(path: string | URL, data: string | Uint8Array): void;
}
declare module "node:perf_hooks" {
  export const performance: { now(): number };
}
declare const Buffer: {
  from(buf: ArrayBufferLike, byteOffset?: number, length?: number): Uint8Array;
};
declare const process: {
  argv: string[];
  stdout: { write(chunk: string): boolean };
  exit(code?: number): never;
};
