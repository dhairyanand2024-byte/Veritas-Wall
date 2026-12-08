/** Human labels for machine-readable taxonomy values + formatting helpers. */

const DEPARTMENT_LABELS = {
  computer_science: 'Computer Science',
  mathematics: 'Mathematics',
  physics: 'Physics',
  engineering: 'Engineering',
  biology: 'Biology',
  chemistry: 'Chemistry',
  business: 'Business',
  economics: 'Economics',
  psychology: 'Psychology',
  law: 'Law',
  medicine: 'Medicine',
  arts_humanities: 'Arts & Humanities',
  education: 'Education',
  administration: 'Administration',
  other: 'Other',
};

const TOPIC_LABELS = {
  broken_process: 'Broken process',
  course_design: 'Course design',
  research_setback: 'Research setback',
  administrative_mistake: 'Administrative mistake',
  career: 'Career',
  campus_life: 'Campus life',
  lesson_learned: 'Lesson learned',
  improvement_idea: 'Improvement idea',
};

const SORT_LABELS = {
  newest: 'Newest',
  attention: 'Attention',
  metoo: 'Me too',
  helpful: 'Helpful',
};

const ROLE_LABELS = {
  student: 'Student',
  staff: 'Staff',
  professor: 'Professor',
};

export const labelFor = (map, key) => map[key] || key;
export const departmentLabel = (key) => labelFor(DEPARTMENT_LABELS, key);
export const topicLabel = (key) => labelFor(TOPIC_LABELS, key);
export const sortLabel = (key) => labelFor(SORT_LABELS, key);
export const roleLabel = (key) => labelFor(ROLE_LABELS, key);

export { DEPARTMENT_LABELS, TOPIC_LABELS, SORT_LABELS, ROLE_LABELS };

/** "2026-10-27" -> "27 Oct 2026" (date only; exact times are never available). */
export function formatDate(isoDate) {
  if (!isoDate) return '';
  const [year, month, day] = isoDate.split('-').map(Number);
  if (!year || !month || !day) return isoDate;
  const months = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec',
  ];
  return `${day} ${months[month - 1]} ${year}`;
}

export function plural(count, singular, pluralForm) {
  return `${count} ${count === 1 ? singular : pluralForm || `${singular}s`}`;
}
