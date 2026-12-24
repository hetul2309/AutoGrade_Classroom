import React, { useState, useRef } from 'react';
import { X, Save, AlertTriangle, ShieldCheck, Upload, FileCode, CheckCircle2, Clock } from 'lucide-react';
import { patchGradeApi, uploadStudentSubmissionByTeacherApi, clearSecurityFlagApi } from '../api';
import { PUBLISHED_TOOLTIP } from '../gradeDisplay';
import { checkFileType } from '../fileTypes';

export default function EditGradeModal({ gradeItem, allowedTypes, published, onClose, onSaveSuccess }) {
  const [marks, setMarks] = useState(gradeItem.marks ?? 0);
  const [reasoning, setReasoning] = useState(gradeItem.reasoning_text || '');
  const [flagged, setFlagged] = useState(gradeItem.flagged || false);
  const [flagReason, setFlagReason] = useState(gradeItem.flag_reason || '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);

  // Upload Assignment state
  const [selectedFile, setSelectedFile] = useState(null);
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState(null);
  const fileInputRef = useRef(null);
  const allowedList = allowedTypes.join(', ');

  // A security-flagged grade is held at 0: the only edit is removing the flag
  const heldBySecurity = gradeItem.flag_type === 'adversarial';
  const hasGradedSubmission = Boolean(gradeItem.grade_id) && !heldBySecurity;
  const [clearing, setClearing] = useState(false);

  const handleClearFlag = async () => {
    setClearing(true);
    setError(null);
    try {
      const updated = await clearSecurityFlagApi(gradeItem.submission_id);
      onSaveSuccess?.(updated, `Flag removed for ${gradeItem.student_name}. "Grade Pending" will now grade this file.`);
    } catch (err) {
      setError(err.message || 'Failed to remove the flag');
    } finally {
      setClearing(false);
    }
  };
  const hasSubmission = Boolean(gradeItem.submission_id && gradeItem.submission_status !== 'no_submission');

  const handleFileChange = (e) => {
    const file = e.target.files?.[0];
    e.target.value = ''; // so picking the same file again is noticed
    setUploadError(null);
    if (!file) {
      setSelectedFile(null);
      return;
    }
    const typeError = checkFileType(file, allowedTypes);
    if (typeError) {
      setUploadError(typeError);
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  };

  const handleUploadSubmit = async () => {
    if (!selectedFile) {
      setUploadError(`Please select a file to upload (${allowedList}).`);
      return;
    }

    setUploading(true);
    setUploadError(null);

    try {
      const updatedItem = await uploadStudentSubmissionByTeacherApi(
        gradeItem.assignment_id,
        gradeItem.student_id,
        selectedFile
      );
      if (onSaveSuccess) {
        onSaveSuccess(
          updatedItem,
          `File uploaded successfully for ${gradeItem.student_name}! Status changed to Pending.`
        );
      }
    } catch (err) {
      setUploadError(err.message || 'Failed to upload assignment file.');
    } finally {
      setUploading(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (!hasGradedSubmission) {
      setError('Cannot edit: submission has not been graded yet. Upload a file first and click Recheck.');
      return;
    }

    setSaving(true);
    setError(null);

    try {
      const updated = await patchGradeApi(gradeItem.grade_id, {
        marks: parseFloat(marks),
        reasoning_text: reasoning,
        flagged: flagged,
        flag_reason: flagged ? flagReason : null,
      });
      if (onSaveSuccess) {
        onSaveSuccess(updated, `Grade updated successfully for ${gradeItem.student_name}!`);
      }
    } catch (err) {
      setError(err.message || 'Failed to save grade changes');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal-content" onClick={(e) => e.stopPropagation()} style={{ maxWidth: '640px' }}>
        {/* Header */}
        <div style={{ padding: '20px 24px', borderBottom: '1px solid var(--border-subtle)', display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div>
            <h3 style={{ fontSize: '1.15rem', fontWeight: '700' }}>Edit Grade & Upload Assignment</h3>
            <div style={{ fontSize: '0.8rem', color: 'var(--text-dim)', marginTop: '2px' }}>
              Student: <span style={{ color: 'var(--text-main)', fontWeight: '600' }}>{gradeItem.student_name}</span> ({gradeItem.student_email})
            </div>
          </div>
          <button onClick={onClose} className="btn-ghost" style={{ padding: '6px' }}>
            <X size={20} />
          </button>
        </div>

        <div style={{ padding: '24px', display: 'flex', flexDirection: 'column', gap: '22px' }}>
          {/* SECTION 1: TEACHER UPLOAD ASSIGNMENT */}
          <div style={{
            padding: '18px 20px',
            background: 'var(--bg-surface)',
            border: '1px solid var(--border-subtle)',
            borderRadius: '14px',
            display: 'flex',
            flexDirection: 'column',
            gap: '12px'
          }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: '8px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <div style={{ width: '32px', height: '32px', borderRadius: '8px', background: 'rgba(99, 102, 241, 0.15)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <Upload size={18} color="var(--primary)" />
                </div>
                <div>
                  <h4 style={{ margin: 0, fontSize: '0.95rem', fontWeight: '700' }}>Upload Student Assignment ({allowedList})</h4>
                  <p style={{ margin: 0, fontSize: '0.78rem', color: 'var(--text-dim)' }}>
                    Submit or replace a file on behalf of the student (for late turn-ins or offline submissions)
                  </p>
                </div>
              </div>

              {/* Status Badge */}
              <div style={{
                fontSize: '0.76rem',
                fontWeight: '600',
                padding: '4px 10px',
                borderRadius: '20px',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                background: !hasSubmission
                  ? 'rgba(156, 163, 175, 0.15)'
                  : gradeItem.submission_status === 'pending'
                  ? 'rgba(234, 179, 8, 0.15)'
                  : 'rgba(16, 185, 129, 0.15)',
                color: !hasSubmission
                  ? 'var(--text-dim)'
                  : gradeItem.submission_status === 'pending'
                  ? '#eab308'
                  : '#34d399'
              }}>
                {!hasSubmission ? (
                  <span>No Submission</span>
                ) : gradeItem.submission_status === 'pending' ? (
                  <><Clock size={12} /><span>Pending</span></>
                ) : (
                  <><CheckCircle2 size={12} /><span>Graded ({gradeItem.marks ?? 0}/{gradeItem.max_marks || 100})</span></>
                )}
              </div>
            </div>

            {hasSubmission && (
              <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', background: 'rgba(255, 255, 255, 0.03)', padding: '8px 12px', borderRadius: '8px', borderLeft: '3px solid var(--primary)' }}>
                <strong>Note:</strong> Uploading a new file will replace the existing submission{gradeItem.original_filename ? <> (<strong>{gradeItem.original_filename}</strong>)</> : null}, clear previous marks, and set the status to <strong>Pending</strong> so it can be re-evaluated.
              </div>
            )}

            {uploadError && (
              <div style={{ padding: '10px 14px', background: 'rgba(239, 68, 68, 0.15)', border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '8px', color: '#f87171', fontSize: '0.84rem' }}>
                {uploadError}
              </div>
            )}

            {/* File Input and Upload Action */}
            <div style={{ display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
              <input
                ref={fileInputRef}
                type="file"
                accept={allowedTypes.join(',')}
                onChange={handleFileChange}
                style={{ display: 'none' }}
                id="teacher-upload-assignment-input"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="btn-secondary"
                disabled={uploading}
                style={{ padding: '8px 14px', fontSize: '0.82rem', display: 'inline-flex', alignItems: 'center', gap: '6px' }}
              >
                <FileCode size={15} />
                <span>{selectedFile ? 'Change File' : `Choose File (${allowedList})`}</span>
              </button>

              {selectedFile ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flex: 1, minWidth: '180px' }}>
                  <span style={{ fontSize: '0.82rem', fontWeight: '600', color: 'var(--text-main)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {selectedFile.name}
                  </span>
                  <span style={{ fontSize: '0.75rem', color: 'var(--text-dim)', whiteSpace: 'nowrap' }}>
                    ({(selectedFile.size / 1024).toFixed(1)} KB)
                  </span>
                </div>
              ) : (
                <span style={{ fontSize: '0.8rem', color: 'var(--text-dim)', fontStyle: 'italic' }}>
                  No file selected
                </span>
              )}

              <button
                type="button"
                id="upload-student-notebook-btn"
                onClick={handleUploadSubmit}
                disabled={!selectedFile || uploading}
                className="btn-primary"
                style={{
                  padding: '8px 16px',
                  fontSize: '0.82rem',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '6px',
                  marginLeft: 'auto',
                  opacity: (!selectedFile || uploading) ? 0.5 : 1,
                  cursor: (!selectedFile || uploading) ? 'not-allowed' : 'pointer'
                }}
              >
                <Upload size={14} />
                <span>{uploading ? 'Uploading...' : 'Upload & Set Pending'}</span>
              </button>
            </div>
          </div>

          {/* DIVIDER */}
          <div style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
            <div style={{ flex: 1, height: '1px', background: 'var(--border-subtle)' }} />
            <span style={{ fontSize: '0.78rem', fontWeight: '600', color: 'var(--text-dim)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
              Manual Grade & Feedback
            </span>
            <div style={{ flex: 1, height: '1px', background: 'var(--border-subtle)' }} />
          </div>

          {/* SECTION 2: MANUAL GRADE EDITING FORM */}
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '18px' }}>
            {error && (
              <div style={{ padding: '12px 16px', background: 'rgba(239, 68, 68, 0.15)', border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '10px', color: '#f87171', fontSize: '0.88rem' }}>
                {error}
              </div>
            )}

            {heldBySecurity && (
              <div style={{ padding: '14px 16px', background: 'rgba(239, 68, 68, 0.08)', border: '1px solid rgba(239, 68, 68, 0.3)', borderRadius: '10px', fontSize: '0.84rem', lineHeight: '1.5', display: 'flex', flexDirection: 'column', gap: '10px' }}>
                <strong>Held at 0 by the security check</strong>
                {!published && gradeItem.scan_detail && (
                  <div style={{ color: 'var(--text-muted)', wordBreak: 'break-word' }}>{gradeItem.scan_detail}</div>
                )}
                <button
                  type="button"
                  onClick={handleClearFlag}
                  disabled={published || clearing}
                  title={published ? PUBLISHED_TOOLTIP : 'Delete the placeholder 0 and set the submission to pending'}
                  className="btn-secondary"
                  style={{ alignSelf: 'flex-start', padding: '8px 14px', fontSize: '0.82rem' }}
                >
                  {clearing ? 'Removing...' : 'Remove flag and grade this file'}
                </button>
              </div>
            )}

            {!hasGradedSubmission && !heldBySecurity && (
              <div style={{ padding: '12px 16px', background: 'rgba(99, 102, 241, 0.08)', border: '1px solid rgba(99, 102, 241, 0.2)', borderRadius: '10px', color: 'var(--text-muted)', fontSize: '0.84rem', lineHeight: '1.5' }}>
                ℹ️ <strong>No evaluated grade on file.</strong> You can upload a file above to set the status to <strong>Pending</strong>, then use <strong>Recheck</strong> in the evaluation table to grade it automatically with the latest rubric.
              </div>
            )}

            {/* Marks Input */}
            <div>
              <label htmlFor="edit-marks-input" style={{ display: 'block', fontSize: '0.85rem', fontWeight: '600', color: 'var(--text-muted)', marginBottom: '8px' }}>
                Awarded Marks (out of {gradeItem.max_marks || 100})
              </label>
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                <input
                  id="edit-marks-input"
                  type="number"
                  step="0.5"
                  min="0"
                  max={gradeItem.max_marks || 100}
                  value={marks}
                  onChange={(e) => setMarks(e.target.value)}
                  className="form-input"
                  style={{ width: '140px', fontWeight: '700', fontSize: '1.1rem' }}
                  disabled={!hasGradedSubmission}
                  required={hasGradedSubmission}
                />
                <span style={{ color: 'var(--text-dim)', fontSize: '0.9rem' }}>/ {gradeItem.max_marks || 100} marks</span>
              </div>
            </div>

            {/* Reasoning Text */}
            <div>
              <label htmlFor="edit-reasoning-textarea" style={{ display: 'block', fontSize: '0.85rem', fontWeight: '600', color: 'var(--text-muted)', marginBottom: '8px' }}>
                Grading Reasoning & Feedback
              </label>
              <textarea
                id="edit-reasoning-textarea"
                rows={4}
                value={reasoning}
                onChange={(e) => setReasoning(e.target.value)}
                className="form-input"
                style={{ resize: 'vertical', lineHeight: '1.5' }}
                placeholder={hasGradedSubmission ? "Explain why this mark was awarded..." : "Available once the submission is evaluated..."}
                disabled={!hasGradedSubmission}
                required={hasGradedSubmission}
              />
            </div>

            {/* Similarity / Plagiarism Toggle */}
            <div style={{ padding: '16px', background: flagged ? 'rgba(239, 68, 68, 0.08)' : 'rgba(255, 255, 255, 0.03)', border: `1px solid ${flagged ? 'rgba(239, 68, 68, 0.3)' : 'var(--border-subtle)'}`, borderRadius: '12px', opacity: hasGradedSubmission ? 1 : 0.6 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                  {flagged ? <AlertTriangle size={20} color="#f87171" /> : <ShieldCheck size={20} color="#34d399" />}
                  <div>
                    <div style={{ fontSize: '0.9rem', fontWeight: '600', color: flagged ? '#f87171' : '#34d399' }}>
                      {flagged ? 'Flagged for Academic Dishonesty / Plagiarism' : 'No Plagiarism Flag'}
                    </div>
                    <div style={{ fontSize: '0.75rem', color: 'var(--text-dim)' }}>
                      Flags are recorded in student audit records
                    </div>
                  </div>
                </div>
                <label style={{ position: 'relative', display: 'inline-flex', alignItems: 'center', cursor: hasGradedSubmission ? 'pointer' : 'not-allowed' }}>
                  <input
                    id="edit-flagged-checkbox"
                    type="checkbox"
                    checked={flagged}
                    onChange={(e) => setFlagged(e.target.checked)}
                    disabled={!hasGradedSubmission}
                    style={{ width: '18px', height: '18px', accentColor: '#ef4444' }}
                  />
                </label>
              </div>

              {flagged && (
                <div style={{ marginTop: '14px' }}>
                  <label style={{ display: 'block', fontSize: '0.8rem', color: 'var(--text-muted)', marginBottom: '6px' }}>
                    Plagiarism Reason / Evidence:
                  </label>
                  <input
                    type="text"
                    value={flagReason}
                    onChange={(e) => setFlagReason(e.target.value)}
                    className="form-input"
                    placeholder="e.g. 95% identical to peer submission..."
                    style={{ fontSize: '0.85rem' }}
                    disabled={!hasGradedSubmission}
                  />
                </div>
              )}
            </div>

            {/* Footer Actions */}
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: '12px', marginTop: '6px' }}>
              <button type="button" onClick={onClose} className="btn-secondary" disabled={saving || uploading}>
                Close
              </button>
              <button
                id="save-grade-btn"
                type="submit"
                className="btn-primary"
                disabled={saving || uploading || !hasGradedSubmission}
                title={!hasGradedSubmission ? 'Upload a file and grade it first before manually modifying marks' : ''}
              >
                <Save size={16} />
                {saving ? 'Saving Changes...' : 'Save Grade'}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
}
