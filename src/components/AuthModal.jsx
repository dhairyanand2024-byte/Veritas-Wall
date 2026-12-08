import { useEffect, useRef, useState } from 'react';
import { startAuthentication, startRegistration } from '@simplewebauthn/browser';
import { api } from '../api/client';
import { useSession } from '../context/SessionContext';
import {
  serializeAttestation,
  serializeAssertion,
  webauthnErrorMessage,
  webauthnSupported,
  WEBAUTHN_FALLBACK_ERROR,
} from '../utils/webauthn';
import { roleLabel } from '../utils/labels';

/**
 * Passkey sign-in / registration modal.
 *
 * Register: invite code + role → WebAuthn create() → verify.
 * Sign in: usernameless WebAuthn get() → verify.
 * The browser never sees Blind_UID, credential ids, or keys — only the
 * server's session cookie plus the 8-char short form returned afterwards.
 */

export function AuthModal({ open, onClose }) {
  const { refresh, isAuthenticated } = useSession();
  const [tab, setTab] = useState('signin');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const [notice, setNotice] = useState(null);
  const [form, setForm] = useState({ invite: '', role: 'student' });
  const dialogRef = useRef(null);
  const firstFieldRef = useRef(null);

  useEffect(() => {
    if (!open) {
      setError(null);
      setNotice(null);
      setBusy(false);
      return undefined;
    }
    firstFieldRef.current?.focus();
    function onKey(event) {
      if (event.key === 'Escape' && !busy) onClose();
    }
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [open, busy, onClose]);

  if (!open) return null;

  if (isAuthenticated && tab === 'signin') {
    // Already signed in: modal shows a friendly close-only state.
    return (
      <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
        <div className="modal" role="dialog" aria-modal="true" aria-labelledby="auth-title">
          <h2 id="auth-title">You are signed in</h2>
          <p className="muted">Your passkey session is active.</p>
          <div className="modal-actions">
            <button type="button" className="btn btn-primary" onClick={onClose}>
              Close
            </button>
          </div>
        </div>
      </div>
    );
  }

  async function runCeremony(kind) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      if (kind === 'register') {
        const options = await api.post('/api/auth/register/options', {
          role: form.role,
          invite_code: form.invite,
        });

        // startRegistration decodes every base64url field (challenge, user.id,
        // excludeCredentials) into the ArrayBuffers the WebAuthn API requires
        // and validates the options first. Hand-rolled decoding misses fields,
        // and strict browsers (Safari, Chrome) then throw a TypeError that
        // aborts the ceremony before any prompt appears.
        const credential = await startRegistration(options.publicKey);

        await api.post(
          '/api/auth/register/verify',
          serializeAttestation(credential, options.ceremony_id),
        );
      } else {
        const options = await api.post('/api/auth/login/options');

        // Same decoding applies to the login (assertion) ceremony.
        const credential = await startAuthentication(options.publicKey);

        await api.post(
          '/api/auth/login/verify',
          serializeAssertion(credential, options.ceremony_id),
        );
      }
      const session = await refresh();
      setNotice(
        kind === 'register'
          ? `Registered. Your pseudonym: #${session?.blind_uid_short || ''}`
          : 'Signed in.',
      );
      setTimeout(onClose, 900);
    } catch (err) {
      if (err && err.code) {
        // ApiError from the server (invalid invite, rate limit, …).
        setError(err.message);
      } else {
        const friendly = webauthnErrorMessage(err);
        // Unknown browser errors keep their technical name visible (it
        // carries no user content) so failures can be diagnosed/reported
        // instead of dead-ending in a generic message.
        if (friendly === WEBAUTHN_FALLBACK_ERROR) {
          const technical = (err && err.name) || 'unknown';
          setError(`${friendly} (browser error: ${technical})`);
        } else {
          setError(friendly);
        }
      }
    } finally {
      setBusy(false);
    }
  }

  function submit(event) {
    event.preventDefault();
    if (!webauthnSupported()) {
      setError('This browser does not support passkeys. Try Chrome, Edge, Safari or Firefox on a recent version.');
      return;
    }
    runCeremony(tab === 'register' ? 'register' : 'signin');
  }

  return (
    <div
      className="modal-backdrop"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose();
      }}
    >
      <div
        ref={dialogRef}
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="auth-title"
      >
        <div className="spread" style={{ marginBottom: 'var(--space-3)' }}>
          <h2 id="auth-title" style={{ margin: 0 }}>
            Your passkey
          </h2>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={onClose}
            aria-label="Close dialog"
            disabled={busy}
          >
            ✕
          </button>
        </div>

        <div className="tabs" role="tablist" aria-label="Authentication mode">
          <button
            type="button"
            role="tab"
            className="tab"
            aria-selected={tab === 'signin'}
            onClick={() => setTab('signin')}
            disabled={busy}
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            className="tab"
            aria-selected={tab === 'register'}
            onClick={() => setTab('register')}
            disabled={busy}
          >
            Register
          </button>
        </div>

        {error ? (
          <p className="form-error" role="alert">
            {error}
          </p>
        ) : null}
        {notice ? (
          <p className="form-success" role="status">
            {notice}
          </p>
        ) : null}

        <form onSubmit={submit} noValidate>
          {tab === 'register' ? (
            <>
              <div className="field">
                <label htmlFor="invite">Invite code</label>
                <input
                  ref={firstFieldRef}
                  id="invite"
                  className="input mono"
                  autoComplete="off"
                  spellCheck="false"
                  placeholder="XXXX-XXXX-XXXX-XXXX-XXXX"
                  value={form.invite}
                  onChange={(event) => setForm({ ...form, invite: event.target.value })}
                  required
                  disabled={busy}
                />
                <span className="hint">
                  Invite codes are single-use and issued by your institution.
                </span>
              </div>
              <div className="field">
                <label htmlFor="role">Role</label>
                <select
                  id="role"
                  className="select"
                  value={form.role}
                  onChange={(event) => setForm({ ...form, role: event.target.value })}
                  disabled={busy}
                >
                  <option value="student">{roleLabel('student')}</option>
                  <option value="staff">{roleLabel('staff')}</option>
                  <option value="professor">{roleLabel('professor')}</option>
                </select>
              </div>
            </>
          ) : (
            <p className="muted">
              Use the passkey saved on this device. No password, no username —
              your device unlocks the session.
            </p>
          )}

          <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
            {busy
              ? 'Waiting for your device…'
              : tab === 'register'
                ? 'Create passkey & register'
                : 'Sign in with passkey'}
          </button>
        </form>

        <div className="security-notice">
          <strong>Security &amp; privacy</strong>
          <ul>
            <li>Login events and IP addresses are logged for security, separately from content.</li>
            <li>Content you post is separated from your account data.</li>
            <li>We never receive a password — only a cryptographic passkey proof.</li>
          </ul>
        </div>
      </div>
    </div>
  );
}