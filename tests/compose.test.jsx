/**
 * Compose page tests: client-side validation, counters, draft autosave &
 * restore, successful submission, and privacy-guard rejection display.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  renderApp,
  installFetchMock,
  standardHandlers,
  makeDetail,
  SESSION_SIGNED_IN,
} from './helpers';

beforeEach(() => {
  // Drafts persist per jsdom window; isolate every test.
  window.sessionStorage.clear();
});

function composeHandlers(overrides = {}) {
  return standardHandlers({
    session: SESSION_SIGNED_IN,
    detail: makeDetail(),
    related: { items: [] },
    ...overrides,
  });
}

async function fillValidForm(user) {
  // The form only mounts once the session check resolves (auth gate).
  await user.selectOptions(
    await screen.findByLabelText('Department'),
    'computer_science',
  );
  await user.selectOptions(screen.getByLabelText('Topic'), 'broken_process');
  await user.type(screen.getByLabelText('Title'), 'Registration crashed on day one');
  await user.type(
    screen.getByLabelText('What happened'),
    'The registration portal crashed under load and nobody owned the recovery plan.',
  );
}

describe('ComposePage', () => {
  it('shows a sign-in gate for anonymous visitors', async () => {
    installFetchMock(
      standardHandlers({
        session: { authenticated: false, blind_uid_short: null },
      }),
    );
    renderApp(['/compose']);

    expect(
      await screen.findByRole('button', { name: /sign in with a passkey/i }),
    ).toBeInTheDocument();
    expect(screen.queryByLabelText('Title')).not.toBeInTheDocument();
  });

  it('validates required fields before any network call', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(composeHandlers());
    renderApp(['/compose']);

    await screen.findByRole('button', { name: /publish anonymously/i });
    await user.click(screen.getByRole('button', { name: /publish anonymously/i }));

    // One alert summarizing every problem; fields also flagged aria-invalid.
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Choose a department.');
    expect(alert).toHaveTextContent('Choose a topic.');
    expect(alert).toHaveTextContent('A title is required.');
    expect(alert).toHaveTextContent('Describe what happened.');
    expect(screen.getByLabelText('Department')).toHaveAttribute('aria-invalid', 'true');
    expect(screen.getByLabelText('Title')).toHaveAttribute('aria-invalid', 'true');
    expect(calls.filter((c) => c.method === 'POST' && c.path === '/api/posts')).toHaveLength(0);
  });

  it('submits trimmed payload and navigates to the new lesson', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      composeHandlers({
        onPost: { status: 201, data: makeDetail({ id: 'new-post' }) },
      }),
    );
    renderApp(['/compose']);

    await fillValidForm(user);
    await user.click(screen.getByRole('button', { name: /publish anonymously/i }));

    await waitFor(() => {
      const post = calls.find((c) => c.method === 'POST' && c.path === '/api/posts');
      expect(post).toBeTruthy();
      expect(post.body).toEqual({
        department: 'computer_science',
        topic: 'broken_process',
        title: 'Registration crashed on day one',
        body: 'The registration portal crashed under load and nobody owned the recovery plan.',
      });
    });

    // Navigated to the detail page (its GET was issued) and the draft cleared.
    await waitFor(() => {
      expect(
        calls.some((c) => c.method === 'GET' && c.path === '/api/posts/new-post'),
      ).toBe(true);
    });
    await waitFor(() => {
      expect(window.sessionStorage.getItem('veritas-draft')).toBeNull();
    });
  });

  it('shows live character counters that flag overflow', async () => {
    const user = userEvent.setup();
    installFetchMock(composeHandlers());
    renderApp(['/compose']);

    const title = await screen.findByLabelText('Title');
    await user.type(title, 'x'.repeat(141));

    const counter = screen.getByText('141/140');
    expect(counter).toHaveClass('over');
  });

  it('autosaves a local draft and restores it on remount', async () => {
    const user = userEvent.setup();
    installFetchMock(composeHandlers());
    const { unmount } = renderApp(['/compose']);

    const title = await screen.findByLabelText('Title');
    await user.type(title, 'A half-written post-mortem');

    // Debounced (500ms) autosave to sessionStorage.
    await waitFor(
      () => {
        const draft = JSON.parse(window.sessionStorage.getItem('veritas-draft'));
        expect(draft.title).toBe('A half-written post-mortem');
      },
      { timeout: 3000 },
    );

    unmount();
    renderApp(['/compose']);
    expect(await screen.findByLabelText('Title')).toHaveValue('A half-written post-mortem');
  });

  it('renders the privacy-guard rejection with its plain-language reason', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      composeHandlers({
        onPost: {
          status: 422,
          data: {
            detail: {
              code: 'privacy_guard_rejected',
              category: 'email_address',
              reason:
                'Remove the email address (and any other contact details) and try again. Focus on the process, not people.',
            },
          },
        },
      }),
    );
    renderApp(['/compose']);

    await fillValidForm(user);
    await user.click(screen.getByRole('button', { name: /publish anonymously/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Blocked by the privacy guard:');
    expect(alert).toHaveTextContent('Remove the email address');
    // The matched content itself is never echoed back to the user.
    expect(alert).not.toHaveTextContent('@');

    // Inputs keep their values so the author can edit and retry.
    expect(screen.getByLabelText('Title')).toHaveValue('Registration crashed on day one');

    // No navigation happened and the draft survives the rejection.
    expect(
      calls.filter((c) => c.method === 'GET' && /^\/api\/posts\/[^/]+$/.test(c.path)),
    ).toHaveLength(0);
    await waitFor(() => {
      const draft = JSON.parse(window.sessionStorage.getItem('veritas-draft'));
      expect(draft.body).toContain('registration portal crashed');
    });
  });

  it('includes the optional improvement field only when filled', async () => {
    const user = userEvent.setup();
    const calls = installFetchMock(
      composeHandlers({ onPost: { status: 201, data: makeDetail({ id: 'n2' }) } }),
    );
    renderApp(['/compose']);

    await fillValidForm(user);
    await user.click(screen.getByRole('button', { name: /publish anonymously/i }));

    await waitFor(() => {
      const post = calls.find((c) => c.method === 'POST' && c.path === '/api/posts');
      expect(post).toBeTruthy();
      expect(post.body).not.toHaveProperty('what_should_change');
    });
  });
});
