import React from "react";

/**
 * The SSI trust triangle: the issuer signs, the holder keeps and presents,
 * the verifier checks the signature against the Trust Registry. Uses
 * userSpaceOnUse gradients so horizontal edges render at full opacity.
 */
export const TrustTriangle: React.FC = () => (
  <svg className="ssi-triangle" viewBox="0 0 520 370" role="img" aria-labelledby="triangle-title triangle-desc">
    <title id="triangle-title">SSI trust triangle</title>
    <desc id="triangle-desc">Issuer issues a credential to the holder; the holder presents it to the verifier; the verifier checks issuer trust in the Trust Registry.</desc>
    <defs>
      <linearGradient id="tt-edge" gradientUnits="userSpaceOnUse" x1="92" y1="54" x2="428" y2="306">
        <stop offset="0" stopColor="var(--tblr-primary)" />
        <stop offset="1" stopColor="#2dd4bf" />
      </linearGradient>
      <linearGradient id="tt-edge-horizontal" gradientUnits="userSpaceOnUse" x1="138" y1="306" x2="382" y2="306">
        <stop offset="0" stopColor="#38bdf8" />
        <stop offset="1" stopColor="#2dd4bf" />
      </linearGradient>
      <radialGradient id="tt-node-halo" cx="50%" cy="50%" r="50%">
        <stop offset="0" stopColor="var(--tblr-primary)" stopOpacity="0.28" />
        <stop offset="1" stopColor="var(--tblr-primary)" stopOpacity="0" />
      </radialGradient>
      <marker id="tt-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
        <path d="M0 0 10 5 0 10z" fill="#2dd4bf" />
      </marker>
    </defs>

    {/* Subtle connections to central Trust Registry */}
    <g fill="none" stroke="currentColor" strokeOpacity=".22" strokeDasharray="3 6">
      <path d="M260 198 260 92M260 198 112 300M260 198 408 300" />
    </g>

    {/* Primary verifiable trust edges */}
    <g fill="none" strokeWidth="2.5" strokeLinecap="round">
      <path d="M234 86 116 274" stroke="url(#tt-edge)" markerEnd="url(#tt-arrow)" />
      <path d="M138 306H378" stroke="url(#tt-edge-horizontal)" markerEnd="url(#tt-arrow)" />
      <path className="ssi-triangle-flow" d="M404 274 286 86" stroke="url(#tt-edge)" strokeDasharray="6 7" opacity=".88" markerEnd="url(#tt-arrow)" />
    </g>

    <g className="ssi-triangle-labels" fill="currentColor" fontSize="13" fontWeight="600" textAnchor="middle">
      <text x="150" y="168" transform="rotate(-58 150 168)">issues credential</text>
      <text x="260" y="334">presents proof</text>
      <text x="370" y="168" transform="rotate(58 370 168)">trusts issuer</text>
    </g>

    {[
      { x: 260, y: 54, label: "Issuer", sub: "signs" },
      { x: 92, y: 306, label: "Holder", sub: "keeps & consents" },
      { x: 428, y: 306, label: "Verifier", sub: "checks" },
    ].map((node) => (
      <g key={node.label} transform={`translate(${node.x} ${node.y})`}>
        <circle r="50" fill="url(#tt-node-halo)" />
        <circle r="36" className="ssi-triangle-node" />
        <circle r="36" fill="none" stroke="url(#tt-edge)" strokeWidth="2.2" />
        <text y="5" textAnchor="middle" fontSize="14" fontWeight="700" fill="currentColor">{node.label}</text>
        <text y="55" textAnchor="middle" fontSize="12" fill="currentColor" opacity=".72">{node.sub}</text>
      </g>
    ))}

    <g transform="translate(260 198)">
      <rect x="-66" y="-22" width="132" height="44" rx="12" className="ssi-triangle-node" />
      <rect x="-66" y="-22" width="132" height="44" rx="12" fill="none" stroke="url(#tt-edge)" strokeOpacity=".55" strokeWidth="1.4" />
      <text y="5" textAnchor="middle" fontSize="12.5" fontWeight="700" fill="currentColor">Trust Registry</text>
    </g>
  </svg>
);
