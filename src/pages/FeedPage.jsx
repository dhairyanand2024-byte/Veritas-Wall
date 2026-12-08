import { useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import { useMeta } from '../hooks/useMeta';
import { PostCard } from '../components/PostCard';
import { Pagination } from '../components/Pagination';
import { SkeletonFeed, EmptyState, ErrorState } from '../components/states';
import { useUI } from '../context/UIContext';
import { useSession } from '../context/SessionContext';

/**
 * Feed page. Filter/sort/pagination state lives in the URL (shareable,
 * back-button friendly): ?dept=&topic=&sort=&page=
 */

const PAGE_SIZE = 10;

export function FeedPage() {
  const [params, setParams] = useSearchParams();
  const { meta } = useMeta();
  const { openAuth } = useUI();
  const { isAuthenticated } = useSession();

  const dept = params.get('dept') || '';
  const topic = params.get('topic') || '';
  const sort = params.get('sort') || 'newest';
  const page = Math.max(1, Number(params.get('page')) || 1);

  const [state, setState] = useState({ status: 'loading', data: null, error: null });

  const load = useCallback(async () => {
    setState((prev) => ({ ...prev, status: 'loading', error: null }));
    const query = new URLSearchParams({ sort, page: String(page), page_size: String(PAGE_SIZE) });
    if (dept) query.set('dept', dept);
    if (topic) query.set('topic', topic);
    try {
      const data = await api.get(`/api/posts?${query.toString()}`);
      setState({ status: 'ready', data, error: null });
    } catch (err) {
      setState({ status: 'error', data: null, error: err.message });
    }
  }, [dept, topic, sort, page]);

  useEffect(() => {
    load();
  }, [load]);

  function update(key, value) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key !== 'page') next.delete('page'); // filters reset pagination
    setParams(next, { replace: false });
  }

  const items = state.data?.items || [];

  return (
    <section aria-labelledby="feed-heading">
      <div className="spread">
        <h1 id="feed-heading">Lessons from things that went wrong</h1>
      </div>
      <p className="muted">
        Anonymous post-mortems from verified students, staff and professors.
        Learn from what broke — and what should change.
      </p>

      <div className="toolbar">
        <div className="field">
          <label htmlFor="filter-dept">Department</label>
          <select
            id="filter-dept"
            className="select"
            value={dept}
            onChange={(e) => update('dept', e.target.value)}
          >
            <option value="">All departments</option>
            {meta.departments.map((d) => (
              <option key={d} value={d}>
                {d.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="filter-topic">Topic</label>
          <select
            id="filter-topic"
            className="select"
            value={topic}
            onChange={(e) => update('topic', e.target.value)}
          >
            <option value="">All topics</option>
            {meta.topics.map((t) => (
              <option key={t} value={t}>
                {t.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <label htmlFor="filter-sort">Sort</label>
          <select
            id="filter-sort"
            className="select"
            value={sort}
            onChange={(e) => update('sort', e.target.value)}
          >
            {meta.sorts.map((s) => (
              <option key={s} value={s}>
                {s.replaceAll('_', ' ')}
              </option>
            ))}
          </select>
        </div>

        {(dept || topic || sort !== 'newest') && (
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => setParams({})}
          >
            Clear filters
          </button>
        )}
      </div>

      {state.status === 'loading' && !state.data ? <SkeletonFeed /> : null}

      {state.status === 'error' ? (
        <ErrorState message={state.error} onRetry={load} />
      ) : null}

      {state.status !== 'error' && state.data && items.length === 0 ? (
        <EmptyState
          title="No lessons match these filters."
          action={
            isAuthenticated ? null : (
              <button type="button" className="btn" onClick={openAuth}>
                Sign in to write the first one
              </button>
            )
          }
        >
          Try different filters, or write the first post-mortem for this
          combination.
        </EmptyState>
      ) : null}

      {items.map((post) => (
        <PostCard key={post.id} post={post} />
      ))}

      {state.data ? (
        <Pagination
          page={state.data.page}
          totalPages={state.data.total_pages}
          onChange={(p) => update('page', String(p))}
        />
      ) : null}
    </section>
  );
}
