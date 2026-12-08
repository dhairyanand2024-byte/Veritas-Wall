/** Loading / empty / error state primitives shared across pages. */

export function Loading({ label = 'Loading…' }) {
  return (
    <div className="empty-state" role="status" aria-live="polite">
      <span className="faint">{label}</span>
    </div>
  );
}

export function SkeletonFeed({ count = 4 }) {
  return (
    <div role="status" aria-label="Loading lessons">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="skeleton skeleton-card" />
      ))}
      <span className="visually-hidden">Loading lessons…</span>
    </div>
  );
}

export function EmptyState({ title, children, action }) {
  return (
    <div className="empty-state">
      <p>
        <strong>{title}</strong>
      </p>
      {children ? <p className="faint">{children}</p> : null}
      {action}
    </div>
  );
}

export function ErrorState({ message, onRetry }) {
  return (
    <div className="error-state" role="alert">
      <p>
        <strong>Something went wrong.</strong>
      </p>
      <p>{message || 'Please try again.'}</p>
      {onRetry ? (
        <button type="button" className="btn" onClick={onRetry}>
          Try again
        </button>
      ) : null}
    </div>
  );
}
