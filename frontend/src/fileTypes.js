/**
 * fileTypes.js
 * Submission file types. Mirrors the rules in backend/app/uploads.py; the server
 * remains the authority.
 */

export const FILE_TYPES = ['.ipynb', '.py', '.java', '.cpp', '.c', '.js', '.html'];

export function getAllowedTypes(assignment) {
  const types = assignment?.allowed_file_types;
  return types?.length ? types : ['.ipynb'];
}

/** Returns the error message for a file the assignment does not accept, else null. */
export function checkFileType(file, allowedTypes) {
  const dot = file.name.lastIndexOf('.');
  const extension = dot === -1 ? '' : file.name.slice(dot).toLowerCase();
  if (allowedTypes.includes(extension)) return null;
  return `This assignment accepts only: ${allowedTypes.join(', ')}`;
}
