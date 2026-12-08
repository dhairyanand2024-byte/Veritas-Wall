/** base64url helpers for WebAuthn payloads (ArrayBuffer <-> URL-safe base64). */

export function bufferToBase64url(buffer) {
  const bytes = buffer instanceof ArrayBuffer ? new Uint8Array(buffer) : buffer;
  let binary = '';
  for (let i = 0; i < bytes.length; i += 1) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export function base64urlToBuffer(value) {
  const padded = value.replace(/-/g, '+').replace(/_/g, '/');
  const binary = atob(padded + '='.repeat((4 - (padded.length % 4)) % 4));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return bytes.buffer;
}

/**
 * Encoding helper for credential serialization.
 *
 * Accepts both raw `navigator.credentials` output (ArrayBuffer fields) and
 * the JSON-ready credential returned by @simplewebauthn/browser's
 * startRegistration/startAuthentication (already base64url strings) —
 * encoding is applied only where needed, never twice.
 */
function asBase64url(value) {
  if (value == null) return value;
  return typeof value === 'string' ? value : bufferToBase64url(value);
}

function extensionResults(credential) {
  // The WebAuthn spec exposes extensions via the getClientExtensionResults()
  // method; the bare property only exists on hand-built test doubles.
  if (typeof credential.getClientExtensionResults === 'function') {
    return credential.getClientExtensionResults();
  }
  return credential.clientExtensionResults || {};
}

/** Serialize navigator.credentials.create() output for POST .../register/verify. */
export function serializeAttestation(credential, ceremonyId) {
  const response = {
    clientDataJSON: asBase64url(credential.response.clientDataJSON),
    attestationObject: asBase64url(credential.response.attestationObject),
  };
  const transports =
    typeof credential.response.getTransports === 'function'
      ? credential.response.getTransports()
      : credential.response.transports;
  if (transports) response.transports = transports;
  return {
    ceremony_id: ceremonyId,
    id: credential.id,
    rawId: asBase64url(credential.rawId),
    type: credential.type || 'public-key',
    response,
    clientExtensionResults: extensionResults(credential),
  };
}

/** Serialize navigator.credentials.get() output for POST .../login/verify. */
export function serializeAssertion(credential, ceremonyId) {
  return {
    ceremony_id: ceremonyId,
    id: credential.id,
    rawId: asBase64url(credential.rawId),
    type: credential.type || 'public-key',
    response: {
      clientDataJSON: asBase64url(credential.response.clientDataJSON),
      authenticatorData: asBase64url(credential.response.authenticatorData),
      signature: asBase64url(credential.response.signature),
      userHandle: credential.response.userHandle
        ? asBase64url(credential.response.userHandle)
        : null,
    },
    clientExtensionResults: extensionResults(credential),
  };
}

/** True when this browser supports WebAuthn passkeys at all. */
export function webauthnSupported() {
  return (
    typeof window !== 'undefined' &&
    typeof window.PublicKeyCredential === 'function' &&
    typeof navigator !== 'undefined' &&
    !!navigator.credentials &&
    typeof navigator.credentials.create === 'function'
  );
}

/**
 * The catch-all message, exported so callers can detect "unknown error"
 * cases and surface the technical error name for diagnosis.
 */
export const WEBAUTHN_FALLBACK_ERROR =
  'The passkey ceremony could not be completed. Please try again.';

/** Map browser WebAuthn errors to safe, friendly messages. */
export function webauthnErrorMessage(err) {
  const name = err && err.name;
  if (name === 'NotAllowedError') {
    return 'Passkey prompt was cancelled or timed out. Try again when you are ready.';
  }
  if (name === 'InvalidStateError') {
    return 'This device already has a passkey registered for Veritas Wall. Try signing in instead.';
  }
  if (name === 'NotSupportedError') {
    return 'This device or browser does not support passkeys yet.';
  }
  if (name === 'SecurityError') {
    return 'The passkey ceremony was blocked by the browser. Check that you are on localhost or HTTPS.';
  }
  if (name === 'AbortError') {
    return 'The passkey prompt was cancelled. Try again.';
  }
  if (name === 'SimpleWebAuthnError') {
    return 'The server sent passkey options this browser could not understand. Reload the page and try again.';
  }
  return WEBAUTHN_FALLBACK_ERROR;
}
