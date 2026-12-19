import React from 'react';
import { FILE_TYPES } from '../fileTypes';

/** Checkbox list of the file types students may submit. */
export default function FileTypeSelector({ value, onChange }) {
  const toggle = (type) => {
    const next = value.includes(type) ? value.filter((t) => t !== type) : [...value, type];
    onChange(FILE_TYPES.filter((t) => next.includes(t)));
  };

  return (
    <fieldset style={{ border: 'none', padding: 0, margin: 0 }}>
      <legend style={{ fontSize: '0.82rem', fontWeight: '600', color: 'var(--text-muted)', marginBottom: '6px' }}>
        Allowed Submission File Types
      </legend>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px' }}>
        {FILE_TYPES.map((type) => {
          const checked = value.includes(type);
          return (
            <label
              key={type}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                padding: '6px 12px',
                borderRadius: '8px',
                cursor: 'pointer',
                fontSize: '0.84rem',
                fontFamily: 'var(--font-mono)',
                color: 'var(--text-main)',
                background: checked ? 'var(--bg-card-hover)' : 'var(--input-bg)',
                border: `1px solid ${checked ? 'var(--primary)' : 'var(--border-subtle)'}`,
              }}
            >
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
      <div style={{ fontSize: '0.74rem', color: value.length ? 'var(--text-dim)' : '#ef4444', marginTop: '4px' }}>
        {value.length ? 'Students can submit a single file of any selected type.' : 'Select at least one allowed file type.'}
      </div>
    </fieldset>
  );
}
