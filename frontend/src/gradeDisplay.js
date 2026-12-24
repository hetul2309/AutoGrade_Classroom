/**
 * gradeDisplay.js
 * How flags and security-scan results appear in the teacher's table. Grades
 * without flag_type (everything stored before it existed) keep their old look.
 */

export const PUBLISHED_TOOLTIP =
  'Results are published. Unpublish them to scan, grade or clear flags.';

/** The small chip under a row's status, or null for none. */
export function scanIndicator(item, published) {
  if (published || !item.submission_id) return null;
  switch (item.scan_status) {
    case 'clean':
    case 'cleared':
      return { label: 'scanned', tone: 'ok' };
    case 'adversarial':
      return item.flag_type === 'adversarial' ? { label: 'flagged', tone: 'bad' } : null;
    case 'error':
      return { label: 'scan failed', tone: 'warn' };
    default:
      return null; // unscanned, or a row from before scanning existed
  }
}

export function canScan(item) {
  return Boolean(item.submission_id) && ['unscanned', 'error'].includes(item.scan_status);
}

/** Warning shown before publishing, or null when nothing is held by the scan. */
export function publishWarning(grades) {
  const count = grades.filter((g) => g.scan_status === 'adversarial').length;
  if (count === 0) return null;
  const subject = count === 1 ? '1 submission is' : `${count} submissions are`;
  return `${subject} flagged by the security check and will receive 0. Publish anyway?`;
}

/** Tooltip and accessible name of a row's download button. */
export function downloadLabel(item) {
  return [item.student_name, item.original_filename].filter(Boolean).join(' - ') || 'Download file';
}

/** The "AI Reason" column of the CSV export. */
export function csvReason(item) {
  if (item.display_reasoning) return item.display_reasoning;
  const text = item.reasoning_text || '';
  if (!item.flagged || !item.flag_reason) return text;
  return text ? `[Flagged: ${item.flag_reason}] ${text}` : `[Flagged: ${item.flag_reason}]`;
}

/** True when the flagged banner must not claim every flag is a code match. */
export function hasTypedFlags(grades) {
  return grades.some((g) => g.flagged && g.flag_type);
}
