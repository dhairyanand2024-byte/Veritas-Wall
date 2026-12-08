/**
 * Small, dependency-free API client.
 *
 * - Always sends cookies (session auth), expects JSON.
 * - Normalizes every failure into an ApiError with { status, code, message }.
 * - Never logs payloads or sensitive data to the console.
 */

export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

async function parseError(response) {
  let code = 'error';
  let message = 'Something went wrong. Please try again.';
  try {
    const data = await response.json();
    const detail = data && data.detail;
    if (typeof detail === 'string') {
      message = detail;
    } else if (detail && typeof detail === 'object') {
      if (detail.code) code = detail.code;
      if (detail.reason) message = detail.reason;
      else if (detail.message) message = detail.message;
    }
  } catch {
    // Non-JSON error body: keep the generic message.
  }
  // Map a few statuses to friendlier generic wording when nothing else fits.
  if (response.status === 401 && code === 'error') {
    code = 'unauthenticated';
    message = 'Your session has expired. Please sign in again.';
  } else if (response.status === 429 && code === 'error') {
    code = 'rate_limited';
    message = 'Too many attempts. Please wait a moment and try again.';
  } else if (response.status === 404 && code === 'error') {
    code = 'not_found';
    message = 'Not found.';
  }
  return new ApiError(response.status, code, message);
}

async function request(path, { method = 'GET', body, signal } = {}) {
  const options = {
    method,
    credentials: 'include',
    headers: {},
    signal,
  };
  if (body !== undefined) {
    options.headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(body);
  }

  let response;
  try {
    response = await fetch(path, options);
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw new ApiError(0, 'network_error', 'Cannot reach the server. Check your connection and try again.');
  }

  if (!response.ok) {
    throw await parseError(response);
  }

  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    throw new ApiError(response.status, 'invalid_response', 'The server returned an unexpected response.');
  }
}

export const api = {
  get: (path, opts) => request(path, { ...opts, method: 'GET' }),
  post: (path, body, opts) => request(path, { ...opts, method: 'POST', body }),
  put: (path, body, opts) => request(path, { ...opts, method: 'PUT', body }),
  del: (path, opts) => request(path, { ...opts, method: 'DELETE' }),
};
