import React from 'react';
import { AlertTriangle } from 'lucide-react';

/** The "AI Reasoning & Evaluation" cell of the evaluation table. */
export default function ReasoningCell({ item, isNoSub }) {
  // Set only for grades with a flag_type; the server composes the flag lines.
  if (item.display_reasoning) {
    return (
      <div style={{ fontSize: '0.84rem', color: '#fca5a5', lineHeight: '1.45', whiteSpace: 'pre-line' }}>
        {item.display_reasoning}
      </div>
    );
  }
  return item.reasoning_text ? (
    <div>
      {/* Copy case alert badge if flagged */}
      {item.flagged && (
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: '5px', background: 'rgba(239, 68, 68, 0.15)', color: '#f87171', padding: '3px 8px', borderRadius: '6px', fontSize: '0.74rem', fontWeight: '700', marginBottom: '6px' }}>
          <AlertTriangle size={12} />
          <span>Copy Case Detected</span>
        </div>
      )}

      <div style={{ fontSize: '0.84rem', color: isNoSub ? '#f87171' : item.flagged ? '#fca5a5' : 'var(--text-bright)', lineHeight: '1.45' }}>
        {item.reasoning_text}
      </div>

      {/* Additional Flag Reason Inspector if available */}
      {item.flag_reason && item.flag_reason !== item.reasoning_text && (
        <div style={{ marginTop: '6px', fontSize: '0.78rem', color: 'var(--text-dim)', background: 'rgba(0,0,0,0.25)', padding: '6px 10px', borderRadius: '6px' }}>
          <strong>Details:</strong> {item.flag_reason}
        </div>
      )}
    </div>
  ) : (
    <span style={{ fontSize: '0.8rem', color: 'var(--text-dim)' }}>Awaiting grading</span>
  );
}
