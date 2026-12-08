import { useCallback, useEffect, useState } from 'react';
import { useParams, useNavigate, Link } from 'react-router-dom';
import { api, ApiError } from '../api/client';
import { departmentLabel, topicLabel, formatDate } from '../utils/labels';
import { ReactionPanel } from '../components/ReactionPanel';
import { RelatedLessons } from '../components/RelatedLessons';
import { ConfirmDialog } from '../components/ConfirmDialog';
import { ErrorState, Loading } from '../components/states';
import { useSession } from '../context/SessionContext';

/**
 * Post detail: full text, reactions (stars / Me too / Helpful), delete for
 * the author with a confirmation dialog, and related lessons.
 */

export function PostDetailPage() {
  const { postId } = useParams();
  const navigate = useNavigate();
  const { isAuthenticated } = useSession();

  const [state, setState] = useState({ status: 'loading', post: null, error: null });
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState(null);

  const load = useCallback(async () => {
    setState((prev) => ({ ...prev, status: 'loading', error: null }));
    try {
      const post = await api.get(`/api/posts/${postId}`);
      setState({ status: 'ready', post, error: null });
    } catch (err) {
      setState({
        status: 'error',
        post: null,
        error: err instanceof ApiError && err.status === 404
          ? 'This lesson does not exist or was removed by its author.'
          : err.message,
      });
    }
  }, [postId]);

  useEffect(() => {
    load();
  }, [load]);

  async function confirmDelete() {
    setDeleting(true);
    setDeleteError(null);
    try {
      await api.del(`/api/posts/${postId}`);
      navigate('/');
    } catch (err) {
      setDeleteError(err.message);
      setDeleting(false);
    }
  }

  if (state.status === 'loading') return <Loading label="Loading lesson…" />;
  if (state.status === 'error') {
    return (
      <>
        <ErrorState message={state.error} onRetry={load} />
        <p style={{ textAlign: 'center' }}>
          <Link className="btn btn-sm" to="/">
            Back to feed
          </Link>
        </p>
      </>
    );
  }

  const post = state.post;

  return (
    <article aria-labelledby="post-title">
      <div className="post-meta" style={{ marginBottom: 'var(--space-2)' }}>
        <span className="badge">{departmentLabel(post.department)}</span>
        <span className="badge">{topicLabel(post.topic)}</span>
        <span className="faint">{formatDate(post.created_date)}</span>
      </div>

      <h1 id="post-title">{post.title}</h1>

      <ReactionPanel
        postId={post.id}
        post={post}
        disabled={!isAuthenticated}
        onUpdate={(updated) => setState((prev) => ({ ...prev, post: { ...prev.post, ...updated } }))}
      />

      {deleteError ? (
        <p className="form-error" role="alert">
          {deleteError}
        </p>
      ) : null}

      {post.is_mine ? (
        <div className="spread" style={{ marginBottom: 'var(--space-4)' }}>
          <span className="badge">This is your post</span>
          <button
            type="button"
            className="btn btn-danger btn-sm"
            onClick={() => setConfirmOpen(true)}
          >
            Delete lesson
          </button>
        </div>
      ) : null}

      <div className="stack">
        <p style={{ whiteSpace: 'pre-wrap', fontSize: '1.02rem' }}>{post.body}</p>

        {post.what_should_change ? (
          <>
            <hr className="divider" />
            <h2>What should change</h2>
            <p style={{ whiteSpace: 'pre-wrap' }}>{post.what_should_change}</p>
          </>
        ) : null}
      </div>

      <hr className="divider" />
      <h2 id="related-heading">Related lessons</h2>
      <RelatedLessons postId={post.id} />

      <ConfirmDialog
        open={confirmOpen}
        title="Delete this lesson?"
        body="This permanently removes the post and its reactions. This cannot be undone."
        confirmLabel="Delete"
        danger
        busy={deleting}
        onConfirm={confirmDelete}
        onCancel={() => setConfirmOpen(false)}
      />
    </article>
  );
}
