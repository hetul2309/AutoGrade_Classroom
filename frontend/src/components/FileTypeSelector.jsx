import React from 'react';
import { FILE_TYPES, chosenTypes, fileChoiceError } from '../fileTypes';

const MODES = [
  ['single', 'Single file type'],
  ['multiple', 'Multiple file types'],
];

const optionStyle = (selected) => ({
  display: 'inline-flex',
  alignItems: 'center',
  gap: '6px',
  padding: '6px 12px',
  borderRadius: '8px',
  cursor: 'pointer',
  fontSize: '0.84rem',
  color: 'var(--text-main)',
  background: selected ? 'var(--bg-card-hover)' : 'var(--input-bg)',
  border: `1px solid ${selected ? 'var(--primary)' : 'var(--border-subtle)'}`,
});

const rowStyle = { display: 'flex', flexWrap: 'wrap', gap: '8px' };

/** Picks the file type, or types, students may submit. `value` comes from initFileChoice(). */
export default function FileTypeSelector({ value, onChange }) {
  const { mode, single, multiple } = value;
  const error = fileChoiceError(value);

  const toggle = (type) => {
    const next = multiple.includes(type) ? multiple.filter((t) => t !== type) : [...multiple, type];
    onChange({ ...value, multiple: next });
  };

  return (
    <fieldset style={{ border: 'none', padding: 0, margin: 0 }}>
      <legend style={{ fontSize: '0.82rem', fontWeight: '600', color: 'var(--text-muted)', marginBottom: '6px' }}>
        Allowed Submission File Types
      </legend>

      <div style={{ ...rowStyle, marginBottom: '8px' }}>
        {MODES.map(([key, label]) => (
          <label key={key} style={optionStyle(mode === key)}>
            <input
              type="radio"
              name="file-type-mode"
              checked={mode === key}
              onChange={() => onChange({ ...value, mode: key })}
              style={{ accentColor: 'var(--primary)' }}
            />
            {label}
          </label>
        ))}
      </div>

      {mode === 'single' ? (
        <select
          aria-label="File type"
          className="form-input"
          value={single}
          onChange={(e) => onChange({ ...value, single: e.target.value })}
          style={{ width: 'auto', minWidth: '160px', fontFamily: 'var(--font-mono)' }}
        >
          {FILE_TYPES.map((type) => (
            <option key={type} value={type}>{type}</option>
          ))}
        </select>
      ) : (
        <div style={rowStyle}>
          {FILE_TYPES.map((type) => {
            const checked = multiple.includes(type);
            return (
              <label key={type} style={{ ...optionStyle(checked), fontFamily: 'var(--font-mono)' }}>
                <input
                  type="checkbox"
                  checked={checked}
                  onChange={() => toggle(type)}
                  style={{ accentColor: 'var(--primary)' }}
                />
                {type}
              </label>
            );
          })}
        </div>
      )}

      <div style={{ fontSize: '0.74rem', color: error ? '#ef4444' : 'var(--text-dim)', marginTop: '4px' }}>
        {error
          || (mode === 'single'
            ? `Students submit one ${chosenTypes(value)[0]} file.`
            : 'Students submit one file of any selected type. Only files of the same type are compared for copying.')}
      </div>
    </fieldset>
  );
}
