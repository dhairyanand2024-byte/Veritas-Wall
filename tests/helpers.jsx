/**
 * Shared test helpers: a route-based fetch mock, sample API payloads that
 * mirror the real backend shapes, and a full-app renderer.
 */

import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { vi } from 'vitest';
import App from '../src/App';
import { SessionProvider } from '../src/context/SessionContext';

// ---------------------------------------------------------------- session
export const SESSION_SIGNED_OUT = { authenticated: false, blind_uid_short: null };
export const SESSION_SIGNED_IN = { authenticated: true, blind_uid_short: 'a1b2c3d4' };

// ------------------------------------------------------------------- meta
export const META = {
  departments: ['computer_science', 'mathematics', 'physics', 'administration', 'other'],
  topics: ['broken_process', 'course_design', 'research_setback', 'lesson_learned'],
  sorts: ['newest', 'attention', 'metoo', 'helpful'],
  roles: ['student', 'staff', 'professor'],
  limits: { title: 140, body: 6000, what_should_change: 2000, page_size: 50 },
};

// ----------------------------------------------------------------- posts
export function makePost(overrides = {}) {
  return {
    id: 'p1',
    title: 'The lab checklist was never updated after the migration',
    excerpt: 'Our lab onboarding checklist still references the retired portal…',
    department: 'computer_science',
    topic: 'course_design',
    created_date: '2026-10-01',
    avg_stars: 4.5,
    star_count: 2,
    star_distribution: { 1: 0, 2: 0, 3: 0, 4: 1, 5: 1 },
    me_too_count: 3,
    helpful_count: 1,
    is_mine: false,
    my_reaction: null,
    ...overrides,
  };
}

export function makeDetail(overrides = {}) {
  return {
    ...makePost(overrides),
    body: 'Our lab onboarding checklist still references the retired submission portal, so new students waste a week finding the wrong upload page.',
    what_should_change: 'Assign an owner per checklist and review it each term.',
    ...overrides,
  };
}

export function makeFeed(items, extra = {}) {
  return {
    items,
    page: 1,
    page_size: 10,
    total: items.length,
    total_pages: Math.max(1, Math.ceil(items.length / 10)),
    sort: 'newest',
    ...extra,
  };
}

// ------------------------------------------------------------ fetch mock
/**
 * installFetchMock(handlers) → calls[]
 *
 * handlers: [{ method, path, response }] where path is a string (exact
 * pathname, query stripped) or RegExp, and response is either
 *   { status?, data } | (ctx) => { status?, data } | Error (thrown).
 * ctx: { path, query, body, calls }.
 */
export function installFetchMock(handlers) {
  const calls = [];
  global.fetch = vi.fn(async (url, options = {}) => {
    const method = (options.method || 'GET').toUpperCase();
    const raw = String(url);
    const [path, query = ''] = raw.split('?');
    const body = options.body ? JSON.parse(options.body) : undefined;
    const call = { url: raw, path, query, method, body };
    calls.push(call);

    const handler = handlers.find(
      (h) =>
        h.method === method &&
        (h.path instanceof RegExp ? h.path.test(path) : h.path === path),
    );
    if (!handler) {
      throw new TypeError(`Unhandled fetch in test: ${method} ${raw}`);
    }
    const result =
      typeof handler.response === 'function'
        ? handler.response({ path, query, body, calls })
        : handler.response;
    if (result instanceof Error) throw result;

    const status = result.status ?? 200;
    return {
      ok: status >= 200 && status < 300,
      status,
      json: async () => result.data,
      text: async () => JSON.stringify(result.data ?? null),
    };
  });
  return calls;
}

/** Standard handler set for most page tests. */
export function standardHandlers({
  session = SESSION_SIGNED_OUT,
  posts = makeFeed([]),
  detail = null,
  related = { items: [] },
  onPost,
  onPut,
  onDelete,
} = {}) {
  const handlers = [
    { method: 'GET', path: '/api/session', response: { data: session } },
    { method: 'GET', path: '/api/meta', response: { data: META } },
    { method: 'GET', path: '/api/posts', response: { data: posts } },
  ];
  if (detail) {
    handlers.push({
      method: 'GET',
      path: /^\/api\/posts\/[^/]+$/,
      response: { data: detail },
    });
    handlers.push({
      method: 'GET',
      path: /^\/api\/posts\/[^/]+\/related$/,
      response: { data: related },
    });
  }
  if (onPost) handlers.push({ method: 'POST', path: '/api/posts', response: onPost });
  if (onPut) {
    handlers.push({
      method: 'PUT',
      path: /^\/api\/posts\/[^/]+\/reaction$/,
      response: onPut,
    });
  }
  if (onDelete) {
    handlers.push({
      method: 'DELETE',
      path: /^\/api\/posts\/[^/]+$/,
      response: onDelete,
    });
  }
  return handlers;
}

// -------------------------------------------------------------- renderer
export function renderApp(initialEntries = ['/']) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <SessionProvider>
        <App />
      </SessionProvider>
    </MemoryRouter>,
  );
}

export { screen };
