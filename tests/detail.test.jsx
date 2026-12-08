/**
 * Post detail tests: reactions (stars / Me too / Helpful) with server
 * state sync, related lessons, author delete confirmation, 404 handling.
 */

import { describe, it, expect } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  renderApp,
  installFetchMock,
  standardHandlers,
  makeDetail,
  makePost,
  makeFeed,
  SESSION_SIGNED_IN,
  SESSION_SIGNED_OUT,
} from './helpers';

const RELATED = {
  items: [
    {
      id: 'p2',
      title: 'The laboratory scheduling double books equipment',
      excerpt: 'Two tabs can write the same slot at once…',
      department: 'physics',
      topic: 'broken_process',
      created_date: '2026-09-20',
      similarity: 0.87,
    },
  ],
};

describe('PostDetailPage', () => {
  it('renders the full lesson with related lessons and similarity', async () => {
    installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_OUT,
        detail: makeDetail(),
        related: RELATED,
      }),
    );
    renderApp(['/posts/p1']);

    expect(await screen.findByRole('heading', { level: 1 })).toHaveTextContent(
      'The lab checklist was never updated',
    );
    expect(screen.getByText(/onboarding checklist still references/)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'What should change' })).toBeInTheDocument();

    const related = await screen.findByRole('heading', { name: 'Related lessons' });
    const list = related.parentElement;
    expect(within(list).getByText(/laboratory scheduling/)).toBeInTheDocument();
    expect(within(list).getByText('0.87')).toBeInTheDocument();
  });

  it('shows the sign-in hint instead of reactions for anonymous visitors', async () => {
    installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_OUT,
        detail: makeDetail(),
        related: { items: [] },
      }),
    );
    renderApp(['/posts/p1']);

    expect(
      await screen.findByText('Sign in with a passkey to react.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /me too/i })).not.toBeInTheDocument();
  });

  it('toggles “Me too” with a partial update and syncs server state', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_IN,
        detail: makeDetail(),
        related: { items: [] },
        onPut: {
          data: makeDetail({
            me_too_count: 4,
            my_reaction: { stars: null, me_too: true, helpful: false },
          }),
        },
      }),
    );
    renderApp(['/posts/p1']);

    const meToo = await screen.findByRole('button', { name: /me too/i });
    expect(meToo).toHaveAttribute('aria-pressed', 'false');
    expect(meToo).toHaveTextContent('3');

    await user.click(meToo);

    await waitFor(() => {
      const put = calls.find((c) => c.method === 'PUT');
      expect(put).toBeTruthy();
      expect(put.path).toBe('/api/posts/p1/reaction');
      expect(put.body).toEqual({ me_too: true }); // only the changed signal
    });

    const updated = await screen.findByRole('button', { name: /me too/i });
    expect(updated).toHaveAttribute('aria-pressed', 'true');
    expect(updated).toHaveTextContent('4');
  });

  it('submits star ratings as a partial update', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_IN,
        detail: makeDetail(),
        related: { items: [] },
        onPut: {
          data: makeDetail({
            my_reaction: { stars: 4, me_too: false, helpful: false },
          }),
        },
      }),
    );
    renderApp(['/posts/p1']);

    await user.click(await screen.findByRole('button', { name: '4 stars' }));

    await waitFor(() => {
      const put = calls.find((c) => c.method === 'PUT');
      expect(put.body).toEqual({ stars: 4 });
    });
  });

  it('lets the author delete after an explicit confirmation', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_IN,
        detail: makeDetail({ is_mine: true }),
        related: { items: [] },
        onDelete: { data: { deleted: true } },
        posts: makeFeed([makePost({ id: 'p9' })]),
      }),
    );
    renderApp(['/posts/p1']);

    expect(await screen.findByText('This is your post')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /delete lesson/i }));

    // Confirmation dialog appears; cancel keeps the post.
    const dialog = await screen.findByRole('alertdialog');
    expect(dialog).toHaveTextContent('Delete this lesson?');
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await waitFor(() =>
      expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument(),
    );
    expect(calls.filter((c) => c.method === 'DELETE')).toHaveLength(0);

    // Confirm for real.
    await user.click(screen.getByRole('button', { name: /delete lesson/i }));
    const dialog2 = await screen.findByRole('alertdialog');
    await user.click(within(dialog2).getByRole('button', { name: 'Delete' }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/posts/p1')).toBe(true);
    });
    // Navigated back to the feed.
    expect(await screen.findByRole('heading', { name: /lessons from things/i })).toBeInTheDocument();
  });

  it('offers no delete control for other people’s posts', async () => {
    installFetchMock(
      standardHandlers({
        session: SESSION_SIGNED_IN,
        detail: makeDetail({ is_mine: false }),
        related: { items: [] },
      }),
    );
    renderApp(['/posts/p1']);

    await screen.findByRole('heading', { level: 1 });
    expect(screen.queryByRole('button', { name: /delete lesson/i })).not.toBeInTheDocument();
  });

  it('explains a missing or removed lesson on 404', async () => {
    installFetchMock([
      ...standardHandlers({ session: SESSION_SIGNED_OUT }).filter(
        (h) => !(h.method === 'GET' && h.path instanceof RegExp),
      ),
      {
        method: 'GET',
        path: /^\/api\/posts\/[^/]+$/,
        response: {
          status: 404,
          data: { detail: { code: 'not_found', message: 'Post not found.' } },
        },
      },
    ]);
    renderApp(['/posts/nope']);

    expect(
      await screen.findByText(/does not exist or was removed/i),
    ).toBeInTheDocument();
  });
});
