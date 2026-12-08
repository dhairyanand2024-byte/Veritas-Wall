/**
 * Auth + session + theme tests: passkey modal (tabs, invite fields,
 * security notice, full mocked ceremony), sign-out flow, theme toggle.
 */

import { describe, it, expect, beforeEach, vi } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import {
  renderApp,
  installFetchMock,
  standardHandlers,
  makeFeed,
  SESSION_SIGNED_IN,
  SESSION_SIGNED_OUT,
} from './helpers';

function b64(bytes) {
  return new Uint8Array(bytes).buffer;
}

function fakeCredential({ userHandle = null } = {}) {
  return {
    id: 'ZmFrZS1jcmVkZW50aWFsLWlk',
    rawId: b64([1, 2, 3, 4]),
    type: 'public-key',
    response: {
      clientDataJSON: b64([9, 9]),
      attestationObject: b64([8, 8, 8]),
      authenticatorData: b64([7, 7]),
      signature: b64([6, 6]),
      userHandle: userHandle ? b64(userHandle) : null,
      getTransports: () => ['internal'],
    },
    // Real PublicKeyCredential exposes extensions via a method (v10 of
    // @simplewebauthn/browser calls it on the credential returned by create()/get()).
    getClientExtensionResults: () => ({}),
    clientExtensionResults: () => ({}),
  };
}

function stubWebAuthn({ create, get } = {}) {
  window.PublicKeyCredential = function PublicKeyCredential() {};
  Object.defineProperty(window.navigator, 'credentials', {
    configurable: true,
    value: {
      create: vi.fn(async () => create || fakeCredential()),
      get: vi.fn(async () => get || fakeCredential()),
    },
  });
}

describe('Auth modal & session', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
  });

  it('opens from the header, has both tabs, and closes on Escape', async () => {
    const user = userEvent.setup();
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
    );
    renderApp(['/']);

    await user.click(await screen.findByRole('button', { name: 'Sign in' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Your passkey');
    expect(screen.getByRole('tab', { name: 'Sign in' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tab', { name: 'Register' })).toBeInTheDocument();

    await user.keyboard('{Escape}');
    await waitFor(() =>
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument(),
    );
  });

  it('register tab shows invite fields and the security notice', async () => {
    const user = userEvent.setup();
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
    );
    renderApp(['/']);

    await user.click(await screen.findByRole('button', { name: 'Sign in' }));
    await user.click(await screen.findByRole('tab', { name: 'Register' }));

    expect(screen.getByLabelText('Invite code')).toBeInTheDocument();
    expect(screen.getByLabelText('Role')).toBeInTheDocument();

    const notice = screen.getByText(/security/i, { selector: '.security-notice strong' });
    const box = notice.closest('.security-notice');
    expect(box).toHaveTextContent(
      'Login events and IP addresses are logged for security, separately from content.',
    );
  });

  it('completes a full mocked registration ceremony and shows the pseudonym', async () => {
    const user = userEvent.setup();
    stubWebAuthn({});
    let session = SESSION_SIGNED_OUT;
    const calls = installFetchMock([
      ...standardHandlers({
        session,
        posts: makeFeed([]),
      }).map((h) =>
        h.method === 'GET' && h.path === '/api/session'
          ? { ...h, response: () => ({ data: session }) }
          : h,
      ),
      {
        method: 'POST',
        path: '/api/auth/register/options',
        response: {
          data: {
            ceremony_id: 'cer-register-1',
            // Mirrors the real server payload (base64url strings on the wire;
            // startRegistration decodes them before calling the Web API).
            publicKey: {
              rp: { id: 'localhost', name: 'Veritas Wall' },
              user: { id: 'AAAA', name: 'a1b2c3d4', displayName: 'a1b2c3d4' },
              challenge: 'AAAA',
              pubKeyCredParams: [
                { type: 'public-key', alg: -8 },
                { type: 'public-key', alg: -7 },
                { type: 'public-key', alg: -257 },
              ],
              timeout: 60000,
              attestation: 'none',
              excludeCredentials: [],
              authenticatorSelection: {
                residentKey: 'required',
                requireResidentKey: true,
                userVerification: 'preferred',
              },
            },
          },
        },
      },
      {
        method: 'POST',
        path: '/api/auth/register/verify',
        response: () => {
          // The server sets the session cookie; the client refreshes after.
          session = { authenticated: true, blind_uid_short: 'f00dface' };
          return { data: session };
        },
      },
    ]);
    renderApp(['/']);

    await user.click(await screen.findByRole('button', { name: 'Sign in' }));
    await user.click(await screen.findByRole('tab', { name: 'Register' }));
    await user.type(screen.getByLabelText('Invite code'), 'ABCD-EFGH-JKLM-NPQR-STUV');
    await user.selectOptions(screen.getByLabelText('Role'), 'professor');
    await user.click(screen.getByRole('button', { name: /create passkey/i }));

    await waitFor(() => {
      const opts = calls.find((c) => c.path === '/api/auth/register/options');
      expect(opts.body).toEqual({ role: 'professor', invite_code: 'ABCD-EFGH-JKLM-NPQR-STUV' });
    });
    await waitFor(() => {
      const verify = calls.find((c) => c.path === '/api/auth/register/verify');
      expect(verify.body.ceremony_id).toBe('cer-register-1');
      expect(verify.body.response.attestationObject).toBeTruthy();
      expect(verify.body.response.clientDataJSON).toBeTruthy();
    });

    expect(
      await screen.findByText(/Your pseudonym: #f00dface/),
    ).toBeInTheDocument();
    // The prompt is invoked exactly once.
    expect(window.navigator.credentials.create).toHaveBeenCalledTimes(1);
  });

  it('completes a usernameless sign-in ceremony', async () => {
    const user = userEvent.setup();
    stubWebAuthn({});
    const calls = installFetchMock([
      ...standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
      {
        method: 'POST',
        path: '/api/auth/login/options',
        response: {
          data: {
            ceremony_id: 'cer-login-1',
            publicKey: {
              challenge: 'AAAA',
              timeout: 60000,
              rpId: 'localhost',
              allowCredentials: [],
              userVerification: 'preferred',
            },
          },
        },
      },
      {
        method: 'POST',
        path: '/api/auth/login/verify',
        response: { data: { authenticated: true, blind_uid_short: '1234abcd' } },
      },
    ]);
    renderApp(['/']);

    await user.click(await screen.findByRole('button', { name: 'Sign in' }));
    await user.click(await screen.findByRole('button', { name: /sign in with passkey/i }));

    await waitFor(() => {
      const verify = calls.find((c) => c.path === '/api/auth/login/verify');
      expect(verify.body.ceremony_id).toBe('cer-login-1');
      expect(verify.body.response.signature).toBeTruthy();
    });
    expect(window.navigator.credentials.get).toHaveBeenCalledTimes(1);
  });

  it('surfaces server-side passkey failures (e.g. invalid invite) inline', async () => {
    const user = userEvent.setup();
    stubWebAuthn({});
    installFetchMock([
      ...standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
      {
        method: 'POST',
        path: '/api/auth/register/options',
        response: {
          status: 422,
          data: { detail: { code: 'invalid_invite', message: 'That invite code is not valid or was already used.' } },
        },
      },
    ]);
    renderApp(['/']);

    await user.click(await screen.findByRole('button', { name: 'Sign in' }));
    await user.click(await screen.findByRole('tab', { name: 'Register' }));
    await user.type(screen.getByLabelText('Invite code'), 'NOPE-NOPE-NOPE-NOPE-NOPE');
    await user.click(screen.getByRole('button', { name: /create passkey/i }));

    // Fails before the authenticator prompt ever opens.
    expect(await screen.findByRole('alert')).toHaveTextContent(
      'That invite code is not valid or was already used.',
    );
    expect(window.navigator.credentials.create).not.toHaveBeenCalled();
  });

  it('shows the pseudonym chip and signs out from the header', async () => {
    const user = userEvent.setup();
    let session = { ...SESSION_SIGNED_IN };
    const calls = installFetchMock(
      standardHandlers({
        session,
        posts: makeFeed([]),
      }).map((h) =>
        h.path === '/api/session' && h.method === 'GET'
          ? { ...h, response: () => ({ data: session }) }
          : h,
      ),
    );
    renderApp(['/']);

    expect(await screen.findByText('#a1b2c3d4')).toBeInTheDocument();

    session = SESSION_SIGNED_OUT;
    await user.click(screen.getByRole('button', { name: 'Sign out' }));

    await waitFor(() => {
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/logout')).toBe(true);
    });
    await waitFor(() => {
      expect(screen.queryByText('#a1b2c3d4')).not.toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });
});

describe('Theme toggle', () => {
  it('flips data-theme on <html> and persists the choice', async () => {
    const user = userEvent.setup();
    installFetchMock(
      standardHandlers({ session: SESSION_SIGNED_OUT, posts: makeFeed([]) }),
    );
    renderApp(['/']);

    expect(document.documentElement).toHaveAttribute('data-theme', 'light');

    await user.click(
      await screen.findByRole('button', { name: /switch to dark theme/i }),
    );

    await waitFor(() => {
      expect(document.documentElement).toHaveAttribute('data-theme', 'dark');
    });
    expect(window.localStorage.getItem('veritas-theme')).toBe('dark');
  });
});
