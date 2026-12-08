/**
 * Feed page tests: rendering, filters/sort/pagination via URL params,
 * empty state, error state with retry, signed-out affordances.
 */

import { describe, it, expect } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  renderApp,
  installFetchMock,
  standardHandlers,
  makePost,
  makeFeed,
  SESSION_SIGNED_IN,
  SESSION_SIGNED_OUT,
} from './helpers';

describe('FeedPage', () => {
  it('renders lesson cards with taxonomy labels and date-only timestamps', async () => {
    const post = makePost();
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_IN, posts: makeFeed([post]) }),
    );
    renderApp(['/']);

    const title = await screen.findByText(post.title);
    const card = title.closest('article');
    expect(within(card).getByText('Computer Science')).toBeInTheDocument();
    expect(within(card).getByText('Course design')).toBeInTheDocument();
    // Date-only, human formatted — exact times never appear.
    expect(within(card).getByText('1 Oct 2026')).toBeInTheDocument();
    expect(within(card).getByText(/Me too 3/)).toBeInTheDocument();
    expect(within(card).getByText(/Helpful 1/)).toBeInTheDocument();
    // Signed in as a non-author: no "yours" badge.
    expect(within(card).queryByText('yours')).not.toBeInTheDocument();
  });

  it('marks the signed-in user’s own posts', async () => {
    const mine = makePost({ is_mine: true });
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_IN, posts: makeFeed([mine]) }),
    );
    renderApp(['/']);
    expect(await screen.findByText('yours')).toBeInTheDocument();
  });

  it('sends department and topic filters to the API and resets the page', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([makePost()]) }),
    );
    renderApp(['/?page=2']);

    await screen.findByText(/lab checklist/);

    await user.selectOptions(screen.getByLabelText('Department'), 'mathematics');
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/posts' && c.query.includes('dept=mathematics'))).toBe(true),
    );

    // Changing a filter drops the page param back to 1.
    await waitFor(() => {
      const feedCall = calls.filter((c) => c.path === '/api/posts').at(-1);
      expect(feedCall.query).not.toContain('page=2');
    });

    await user.selectOptions(screen.getByLabelText('Topic'), 'broken_process');
    await waitFor(() => {
      const feedCall = calls.filter((c) => c.path === '/api/posts').at(-1);
      expect(feedCall.query).toContain('topic=broken_process');
      expect(feedCall.query).toContain('dept=mathematics');
    });
  });

  it('changes sorting via the sort select', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([makePost()]) }),
    );
    renderApp(['/']);

    await screen.findByText(/lab checklist/);
    await user.selectOptions(screen.getByLabelText('Sort'), 'metoo');
    await waitFor(() =>
      expect(calls.some((c) => c.query.includes('sort=metoo'))).toBe(true),
    );
  });

  it('paginates forward and backward', async () => {
    const user = userEvent.setup();
    const handlers = standardHandlers({ session: SESSION_SIGNED_OUT }).filter(
      (h) => !(h.method === 'GET' && h.path === '/api/posts'),
    );
    // The feed echoes the requested page so Previous/Next states stay honest.
    handlers.push({
      method: 'GET',
      path: '/api/posts',
      response: ({ query }) => {
        const page = Number(new URLSearchParams(query).get('page') || 1);
        return { data: makeFeed([makePost()], { page, total_pages: 3 }) };
      },
    });
    const calls = installFetchMock(handlers);
    renderApp(['/']);

    await screen.findByText(/lab checklist/);
    expect(screen.getByText('Page 1 of 3')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /next/i }));
    await waitFor(() => {
      expect(screen.getByText('Page 2 of 3')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: /previous/i }));
    await waitFor(() => {
      const last = calls.filter((c) => c.path === '/api/posts').at(-1);
      expect(last.query).toContain('page=1');
      expect(screen.getByText('Page 1 of 3')).toBeInTheDocument();
    });
  });

  it('shows the empty state and a sign-in prompt when nothing matches', async () => {
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
    );
    renderApp(['/?dept=physics']);

    expect(
      await screen.findByText('No lessons match these filters.'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /sign in to write the first one/i }),
    ).toBeInTheDocument();
  });

  it('shows an error state and recovers on retry', async () => {
    const user = userEvent.setup();
    let attempts = 0;
    installFetchMock([
      ...standardHandlers({ session: SESSION_SIGNED_OUT }).filter(
        (h) => !(h.method === 'GET' && h.path === '/api/posts'),
      ),
      {
        method: 'GET',
        path: '/api/posts',
        response: () => {
          attempts += 1;
          if (attempts === 1) return new Error('boom');
          return { data: makeFeed([makePost()]) };
        },
      },
    ]);
    renderApp(['/']);

    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByText('Cannot reach the server. Check your connection and try again.')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /try again/i }));
    expect(await screen.findByText(/lab checklist/)).toBeInTheDocument();
  });

  it('shows “yours” badge only for own posts in a mixed feed', async () => {
    installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_IN,
        posts: makeFeed([
          makePost(),
          makePost({ id: 'p2', title: 'Second lesson about a broken process', is_mine: true }),
        ]),
      }),
    );
    renderApp(['/']);

    const mine = await screen.findByText('Second lesson about a broken process');
    const card = mine.closest('article');
    expect(within(card).getByText('yours')).toBeInTheDocument();

    const other = screen.getByText(/lab checklist/).closest('article');
    expect(within(other).queryByText('yours')).not.toBeInTheDocument();
  });
});
