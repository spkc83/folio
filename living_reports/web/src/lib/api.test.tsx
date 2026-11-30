import { afterEach, expect, test, vi } from "vitest";
import { newProgressId } from "./api";

afterEach(() => vi.unstubAllGlobals());

test("a progress id does not need crypto.randomUUID (plain HTTP from another computer)", () => {
  // A browser has no crypto.randomUUID on a page that is not localhost or HTTPS.
  const { getRandomValues } = globalThis.crypto;
  vi.stubGlobal("crypto", { getRandomValues: getRandomValues.bind(globalThis.crypto) });
  const a = newProgressId();
  const b = newProgressId();
  expect(a).toMatch(/^p-[0-9a-f]{32}$/);
  expect(a).not.toBe(b);
});
