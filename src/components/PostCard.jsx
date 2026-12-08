import { Link } from 'react-router-dom';
import { departmentLabel, topicLabel, formatDate } from '../utils/labels';

/**
 * Feed card: only the public fields. Reaction aggregates are shown read-only
 * (interactive reactions live on the detail page).
 */

export function PostCard({ post }) {
  return (
    <article className="card post-card">
      <div className="post-meta" style={{ marginBottom: 'var(--space-2)' }}>
        <span className="badge">{departmentLabel(post.department)}</span>
        <span className="badge">{topicLabel(post.topic)}</span>
        <span className="faint">{formatDate(post.created_date)}</span>
        {post.is_mine ? <span className="badge">yours</span> : null}
      </div>

      <h3>
        <Link to={`/posts/${post.id}`} style={{ textDecoration: 'none' }}>
          {post.title}
        </Link>
      </h3>

      <p className="excerpt">{post.excerpt}</p>

      <div className="post-stats">
        <span aria-label={`Average ${post.avg_stars ?? 'unrated'} stars`}>
          ★ {post.avg_stars == null ? '—' : post.avg_stars.toFixed(1)}
          {post.star_count ? ` (${post.star_count})` : ''}
        </span>
        <span aria-label={`${post.me_too_count} Me too`}>Me too {post.me_too_count}</span>
        <span aria-label={`${post.helpful_count} Helpful`}>Helpful {post.helpful_count}</span>
      </div>
    </article>
  );
}
