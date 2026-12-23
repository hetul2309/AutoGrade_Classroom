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

/*
 * The create and edit forms keep both choices, so switching mode and back loses
 * nothing. Only chosenTypes() is saved.
 */
export function initFileChoice(types) {
  const list = types?.length ? types : ['.ipynb'];
  return { mode: list.length > 1 ? 'multiple' : 'single', single: list[0], multiple: list };
}

export function chosenTypes({ mode, single, multiple }) {
  return mode === 'single' ? [single] : FILE_TYPES.filter((t) => multiple.includes(t));
}

/** Returns why the choice cannot be saved, else null. */
export function fileChoiceError(choice) {
  if (choice.mode === 'multiple' && chosenTypes(choice).length < 2) {
    return 'Select at least two file types, or switch to a single file type.';
  }
  return null;
}

/** What students are told to submit. */
export function describeAllowedTypes(types) {
  if (types.length === 1) return `Submit one ${types[0]} file.`;
  return `Submit one file of any of these types: ${types.join(', ')}.`;
}

/** Note on a submission row: how many files there are to compare it with. */
export function describePeers(count, type) {
  if (count === 0) return `No other ${type} file to compare with`;
  return `${count} other ${type} file${count === 1 ? '' : 's'} to compare with`;
}

/** Returns the error message for a file the assignment does not accept, else null. */
export function checkFileType(file, allowedTypes) {
  const dot = file.name.lastIndexOf('.');
  const extension = dot === -1 ? '' : file.name.slice(dot).toLowerCase();
  if (allowedTypes.includes(extension)) return null;
  return `This assignment accepts only: ${allowedTypes.join(', ')}`;
}
