import { Link } from 'react-router-dom';
import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { departmentLabel, formatDate } from '../utils/labels';
import { ErrorState } from './states';

/**
 * Related lessons: cosine similarity ≥ threshold, top 3, fetched from
 * GET /api/posts/:id/related. Similarity values are aggregated statistics,
 * not embeddings.
 */

export function RelatedLessons({ postId }) {
  const [state, setState] = useState({ status: 'loading', items: [], error: null });

  useEffect(() => {
    let cancelled = false;
    setState({ status: 'loading', items: [], error: null });
    api
      .get(`/api/posts/${postId}/related`)
      .then((data) => {
        if (!cancelled) setState({ status: 'ready', items: data.items || [], error: null });
      })
      .catch((err) => {
        if (!cancelled) setState({ status: 'error', items: [], error: err.message });
      });
    return () => {
      cancelled = true;
    };
  }, [postId]);

  if (state.status === 'loading') {
    return (
      <div aria-live="polite">
        <div className="skeleton" style={{ height: 56, marginBottom: 8 }} />
        <div className="skeleton" style={{ height: 56, marginBottom: 8 }} />
      </div>
    );
  }

  if (state.status === 'error') {
    return <ErrorState message={state.error} />;
  }

  if (state.items.length === 0) {
    return (
      <p className="faint">
        No closely related lessons yet. Similarity must reach the configured
        threshold before anything is shown.
      </p>
    );
  }

  return (
    <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
      {state.items.map((item) => (
        <li key={item.id}>
          <Link className="related-item" to={`/posts/${item.id}`}>
            <span>
              <strong>{item.title}</strong>
              <span className="faint" style={{ display: 'block' }}>
                {departmentLabel(item.department)} · {formatDate(item.created_date)}
              </span>
            </span>
            <span className="similarity" aria-label={`Similarity ${Math.round(item.similarity * 100)} percent`}>
              {item.similarity.toFixed(2)}
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}
