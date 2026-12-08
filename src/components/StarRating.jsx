/**
 * Star rating control.
 *
 * Interactive mode (author): five buttons, aria-pressed marks the current
 * value; clicking the active value clears it. Read-only mode renders plain
 * text (no interactive elements) with a screen-reader label.
 */

const STARS = [1, 2, 3, 4, 5];

export function StarRating({ value, onChange, readOnly = false, count }) {
  if (readOnly) {
    const display = value == null ? '☆☆☆☆☆' : '★'.repeat(Math.round(value)) + '☆'.repeat(5 - Math.round(value));
    return (
      <span className="stars">
        <span className="star-readonly" aria-hidden="true">
          {display}
        </span>
        <span className="visually-hidden">
          {value == null
            ? 'No star ratings yet'
            : `${value.toFixed(1)} out of 5 stars from ${count ?? ''} ${count === 1 ? 'person' : 'people'}`.trim()}
        </span>
      </span>
    );
  }

  return (
    <span className="stars" role="group" aria-label="Rate this lesson with 1 to 5 stars">
      {STARS.map((n) => (
        <button
          key={n}
          type="button"
          className={`star-btn${value != null && n <= value ? ' lit' : ''}`}
          aria-pressed={value === n}
          aria-label={`${n} star${n === 1 ? '' : 's'}`}
          onClick={() => onChange(value === n ? null : n)}
        >
          {value != null && n <= value ? '★' : '☆'}
        </button>
      ))}
    </span>
  );
}
