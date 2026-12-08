/**
 * Vitest setup: jest-dom matchers, auto-cleanup, and small jsdom polyfills
 * (matchMedia, scrollTo) that the app expects from a real browser.
 */

import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

// jsdom lacks matchMedia (used by useTheme for the system preference).
if (typeof window !== 'undefined' && !window.matchMedia) {
  window.matchMedia = (query) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  });
}

// jsdom warns loudly on window.scrollTo; the app calls it on error paths.
if (typeof window !== 'undefined') {
  window.scrollTo = () => {};
}
