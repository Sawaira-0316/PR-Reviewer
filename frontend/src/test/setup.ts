import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterEach, beforeEach, expect, vi } from "vitest";
import { FakeEventSource, unmatchedCalls } from "./utils";

// The first visit to the Usage page loads the charts library, which takes a moment.
configure({ asyncUtilTimeout: 10000 });

// Recharts measures its box with ResizeObserver, which jsdom does not have.
class FakeResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

beforeEach(() => {
  vi.stubGlobal("ResizeObserver", FakeResizeObserver);
  vi.stubGlobal("EventSource", FakeEventSource);
  FakeEventSource.instances = [];
  unmatchedCalls.length = 0;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  // A request that no test expected is a bug in the page (or in the test): fail loudly.
  expect(unmatchedCalls, "requests nobody mocked").toEqual([]);
});
