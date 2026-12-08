import { useState } from 'react';
import { StarRating } from './StarRating';
import { api } from '../api/client';

/**
 * Reaction panel: stars + Me too + Helpful.
 *
 * Each signal sends only its own field; the server merges partial updates
 * into one reaction row per (user, post). `onUpdate(post)` refreshes the
 * parent's view of the post.
 */

export function ReactionPanel({ postId, post, disabled, onUpdate }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState(null);

  const my = post.my_reaction || {};

  async function send(payload) {
    if (pending || disabled) return;
    setPending(true);
    setError(null);
    try {
      const updated = await api.put(`/api/posts/${postId}/reaction`, payload);
      onUpdate(updated);
    } catch (err) {
      setError(err.message || 'Could not save your reaction.');
    } finally {
      setPending(false);
    }
  }

  if (disabled) {
    return (
      <>
        <div className="reaction-panel">
          <span className="faint">Sign in with a passkey to react.</span>
        </div>
      </>
    );
  }

  return (
    <div>
      <div className="reaction-panel">
        <StarRating
          value={my.stars ?? null}
          onChange={(stars) => send(stars == null ? { stars: null } : { stars })}
        />
        <button
          type="button"
          className="reaction-btn"
          aria-pressed={my.me_too === true}
          disabled={pending}
          onClick={() => send({ me_too: !my.me_too })}
        >
          Me too <span className="count">{post.me_too_count ?? 0}</span>
        </button>
        <button
          type="button"
          className="reaction-btn"
          aria-pressed={my.helpful === true}
          disabled={pending}
          onClick={() => send({ helpful: !my.helpful })}
        >
          Helpful <span className="count">{post.helpful_count ?? 0}</span>
        </button>
      </div>
      {error ? (
        <p className="form-error" role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}
