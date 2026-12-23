export const academicTitle = "A Governance-Aware Retrieval-Augmented Generation Framework for Secure and Trustworthy Enterprise Knowledge Management.";

/** Three plates and the beam that passes them. */
export default function ProvenanceMark({ className }: { className?: string }) {
  return <svg className={className} viewBox="0 0 48 48" fill="none" aria-hidden="true" focusable="false">
    <g stroke="currentColor" strokeWidth="2.4" strokeLinejoin="round">
      <path d="M8 13l8-6v28l-8 6z"/><path d="M20 13l8-6v28l-8 6z"/><path d="M32 13l8-6v28l-8 6z"/>
    </g>
    <path className="mark-beam" d="M1 24h46" strokeWidth="3" strokeLinecap="round"/>
  </svg>;
}
