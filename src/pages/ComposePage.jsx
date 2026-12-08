import { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import { useMeta } from '../hooks/useMeta';
import { useSession } from '../context/SessionContext';
import { useUI } from '../context/UIContext';

/**
 * Compose page.
 *
 * - Client-side counters mirror the server limits (from /api/meta).
 * - Local draft autosaved to sessionStorage (cleared on success) so a
 *   passkey prompt or refresh never loses work. Drafts never leave the
 *   browser — the guard only runs on submit.
 * - Privacy-guard rejections (422) render the server's plain-language
 *   reason; the matched content itself is never echoed back.
 */

const DRAFT_KEY = 'veritas-draft';

function readDraft() {
  try {
    const raw = window.sessionStorage.getItem(DRAFT_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeDraft(draft) {
  try {
    window.sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
  } catch {
    // Storage blocked: drafting still works in memory.
  }
}

function clearDraft() {
  try {
    window.sessionStorage.removeItem(DRAFT_KEY);
  } catch {
    // Best effort.
  }
}

const EMPTY = { department: '', topic: '', title: '', body: '', what_should_change: '' };

export function ComposePage() {
  const { meta } = useMeta();
  const { isAuthenticated } = useSession();
  const { openAuth } = useUI();
  const navigate = useNavigate();

  const [form, setForm] = useState(() => ({ ...EMPTY, ...(readDraft() || {}) }));
  const [touched, setTouched] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState(null); // { code, message }
  const [savedAt, setSavedAt] = useState(null);
  const saveTimer = useRef(null);

  const limits = meta.limits || { title: 140, body: 6000, what_should_change: 2000 };

  // Debounced local draft autosave (500ms after last keystroke).
  useEffect(() => {
    if (saveTimer.current) clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      const meaningful = Object.entries(form).some(
        ([k, v]) => v && v !== EMPTY[k],
      );
      if (meaningful) {
        writeDraft(form);
        setSavedAt(new Date());
      }
    }, 500);
    return () => clearTimeout(saveTimer.current);
  }, [form]);

  const clientErrors = useMemo(() => {
    const errs = {};
    if (!form.department) errs.department = 'Choose a department.';
    if (!form.topic) errs.topic = 'Choose a topic.';
    if (!form.title.trim()) errs.title = 'A title is required.';
    else if (form.title.length > limits.title) errs.title = `Max ${limits.title} characters.`;
    if (!form.body.trim()) errs.body = 'Describe what happened.';
    else if (form.body.length > limits.body) errs.body = `Max ${limits.body} characters.`;
    if (form.what_should_change.length > limits.what_should_change) {
      errs.what_should_change = `Max ${limits.what_should_change} characters.`;
    }
    return errs;
  }, [form, limits]);

  function set(field, value) {
    setForm((prev) => ({ ...prev, [field]: value }));
  }

  async function submit(event) {
    event.preventDefault();
    setTouched(true);
    if (Object.keys(clientErrors).length > 0) {
      document.getElementById('compose-errors')?.focus();
      return;
    }
    if (!isAuthenticated) {
      openAuth();
      return;
    }

    setSubmitting(true);
    setError(null);
    try {
      const payload = {
        department: form.department,
        topic: form.topic,
        title: form.title.trim(),
        body: form.body.trim(),
      };
      if (form.what_should_change.trim()) {
        payload.what_should_change = form.what_should_change.trim();
      }
      const post = await api.post('/api/posts', payload);
      clearDraft();
      navigate(`/posts/${post.id}`);
    } catch (err) {
      const code = err instanceof ApiError ? err.code : 'error';
      setError({ code, message: err.message });
      setSubmitting(false);
      window.scrollTo({ top: 0 });
    }
  }

  if (!isAuthenticated) {
    return (
      <section aria-labelledby="compose-heading">
        <h1 id="compose-heading">Write a post-mortem</h1>
        <div className="card">
          <p>
            Posting requires a verified passkey so the community stays
            invite-only. Your identity stays separated from your content.
          </p>
          <button type="button" className="btn btn-primary" onClick={openAuth}>
            Sign in with a passkey
          </button>
        </div>
      </section>
    );
  }

  return (
    <section aria-labelledby="compose-heading">
      <h1 id="compose-heading">Write a post-mortem</h1>
      <p className="muted">
        Focus on systems, processes and lessons — not people. The privacy
        guard blocks personal contact details, identifiers and targeted
        harassment before anything is stored.
      </p>

      {error ? (
        <div className="form-error" role="alert" tabIndex={-1} id="compose-errors">
          {error.code === 'privacy_guard_rejected' ? (
            <>
              <strong>Blocked by the privacy guard: </strong>
              {error.message}
            </>
          ) : error.code === 'rate_limited' ? (
            <>
              <strong>Slow down: </strong>
              {error.message}
            </>
          ) : (
            <>{error.message}</>
          )}
        </div>
      ) : null}
      {!error && Object.keys(clientErrors).length > 0 && touched ? (
        <div className="form-error" role="alert" tabIndex={-1} id="compose-errors">
          <strong>Please fix the highlighted fields.</strong>
          <ul style={{ margin: '8px 0 0', paddingLeft: '1.2em' }}>
            {Object.entries(clientErrors).map(([field, message]) => (
              <li key={field}>{message}</li>
            ))}
          </ul>
        </div>
      ) : null}

      <form onSubmit={submit} noValidate>
        <div className="field">
          <label htmlFor="dept">Department</label>
          <select
            id="dept"
            className="select"
            value={form.department}
            onChange={(e) => set('department', e.target.value)}
            aria-invalid={touched && !!clientErrors.department}
            disabled={submitting}
          >
            <option value="">Select a department…</option>
            {meta.departments.map((d) => (
              <option key={d} value={d}>
                {d.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
          {touched && clientErrors.department ? (
            <span className="hint" style={{ color: 'var(--danger)' }}>
              {clientErrors.department}
            </span>
          ) : null}
        </div>

        <div className="field">
          <label htmlFor="topic">Topic</label>
          <select
            id="topic"
            className="select"
            value={form.topic}
            onChange={(e) => set('topic', e.target.value)}
            aria-invalid={touched && !!clientErrors.topic}
            disabled={submitting}
          >
            <option value="">Select a topic…</option>
            {meta.topics.map((t) => (
              <option key={t} value={t}>
                {t.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
          {touched && clientErrors.topic ? (
            <span className="hint" style={{ color: 'var(--danger)' }}>
              {clientErrors.topic}
            </span>
          ) : null}
        </div>

        <div className="field">
          <label htmlFor="title">Title</label>
          <input
            id="title"
            className="input"
            value={form.title}
            maxLength={limits.title + 50}
            onChange={(e) => set('title', e.target.value)}
            aria-invalid={touched && !!clientErrors.title}
            placeholder="What went wrong, in one sentence"
            disabled={submitting}
          />
          <span className={`char-count${form.title.length > limits.title ? ' over' : ''}`}>
            {form.title.length}/{limits.title}
          </span>
        </div>

        <div className="field">
          <label htmlFor="body">What happened</label>
          <textarea
            id="body"
            className="textarea"
            value={form.body}
            maxLength={limits.body + 200}
            onChange={(e) => set('body', e.target.value)}
            aria-invalid={touched && !!clientErrors.body}
            placeholder="Describe the situation, the impact, and the context. Avoid names, emails, phone numbers, course codes and room numbers."
            disabled={submitting}
          />
          <span className={`char-count${form.body.length > limits.body ? ' over' : ''}`}>
            {form.body.length}/{limits.body}
          </span>
        </div>

        <div className="field">
          <label htmlFor="change">What should change (optional)</label>
          <textarea
            id="change"
            className="textarea"
            style={{ minHeight: 90 }}
            value={form.what_should_change}
            maxLength={limits.what_should_change + 100}
            onChange={(e) => set('what_should_change', e.target.value)}
            aria-invalid={touched && !!clientErrors.what_should_change}
            placeholder="A concrete, actionable improvement"
            disabled={submitting}
          />
          <span
            className={`char-count${form.what_should_change.length > limits.what_should_change ? ' over' : ''}`}
          >
            {form.what_should_change.length}/{limits.what_should_change}
          </span>
        </div>

        <div className="row">
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? 'Checking & publishing…' : 'Publish anonymously'}
          </button>
          <span className="faint" role="status">
            {savedAt ? 'Draft saved locally' : 'Drafts are saved in this browser only'}
          </span>
        </div>
      </form>
    </section>
  );
}
