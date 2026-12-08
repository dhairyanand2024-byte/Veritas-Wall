import { useEffect, useState } from 'react';
import { api } from '../api/client';

/**
 * Fetches /api/meta (departments, topics, sorts, limits) once per session.
 * The API is the source of truth; a minimal fallback keeps the UI usable if
 * the endpoint is unreachable (marked as fallback in state).
 */

const FALLBACK = {
  departments: ['computer_science', 'mathematics', 'physics', 'administration', 'other'],
  topics: [
    'broken_process',
    'course_design',
    'research_setback',
    'administrative_mistake',
    'career',
    'campus_life',
    'lesson_learned',
    'improvement_idea',
  ],
  sorts: ['newest', 'attention', 'metoo', 'helpful'],
  roles: ['student', 'staff', 'professor'],
  limits: { title: 140, body: 6000, what_should_change: 2000, page_size: 50 },
};

let cachedMeta = null;

export function useMeta() {
  const [meta, setMeta] = useState(cachedMeta || FALLBACK);
  const [source, setSource] = useState(cachedMeta ? 'api' : 'loading');

  useEffect(() => {
    if (cachedMeta) return undefined;
    let cancelled = false;
    api
      .get('/api/meta')
      .then((data) => {
        if (cancelled) return;
        cachedMeta = data;
        setMeta(data);
        setSource('api');
      })
      .catch(() => {
        if (!cancelled) setSource('fallback');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return { meta, source };
}
