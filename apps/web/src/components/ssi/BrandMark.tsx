import React from "react";
import { Link } from "react-router-dom";

/**
 * Secure SSI logo: a shield carrying the trust triangle (issuer, holder,
 * verifier) with the verified credential at its centre, plus the wordmark.
 * `inverse` is kept for callers; the mark reads on dark and light surfaces.
 */
export const BrandMark: React.FC<{ inverse?: boolean; to?: string; className?: string; tagline?: boolean }> = ({ to = "/", className, tagline = true }) => {
  const id = React.useId().replace(/[^a-zA-Z0-9]/g, "");
  return (
    <Link to={to} className={["navbar-brand ssi-brand d-inline-flex align-items-center gap-2 text-decoration-none", className ?? ""].filter(Boolean).join(" ")} aria-label="Secure SSI Platform home">
      <svg width="36" height="36" viewBox="0 0 40 40" aria-hidden="true" focusable="false" className="ssi-brand-mark flex-shrink-0">
        <defs>
          <linearGradient id={`${id}f`} x1="6" y1="3" x2="34" y2="37" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#818cf8" />
            <stop offset="0.55" stopColor="#4f46e5" />
            <stop offset="1" stopColor="#06b6d4" />
          </linearGradient>
          <linearGradient id={`${id}g`} x1="8" y1="3" x2="22" y2="22" gradientUnits="userSpaceOnUse">
            <stop offset="0" stopColor="#ffffff" stopOpacity="0.45" />
            <stop offset="1" stopColor="#ffffff" stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d="M20 2.5 35 8.3V19c0 8.9-6.1 15.9-15 18.6C11.1 34.9 5 27.9 5 19V8.3z" fill={`url(#${id}f)`} />
        <path d="M20 2.5 35 8.3V19c0 8.9-6.1 15.9-15 18.6C11.1 34.9 5 27.9 5 19V8.3z" fill={`url(#${id}g)`} />
        <path d="M20 12.5 27 24.5H13z" fill="none" stroke="#fff" strokeWidth="1.7" strokeLinejoin="round" opacity="0.9" />
        <circle cx="20" cy="12.5" r="2.8" fill="#fff" />
        <circle cx="13" cy="24.5" r="2.8" fill="#fff" />
        <circle cx="27" cy="24.5" r="2.8" fill="#fff" />
        <circle cx="20" cy="20.5" r="1.5" fill="#a5f3fc" />
      </svg>
      <span className="ssi-brand-text d-flex flex-column lh-1">
        <span className="ssi-brand-name">Secure <span className="ssi-brand-accent">SSI</span></span>
        {tagline && <span className="ssi-brand-tagline d-none d-sm-block">Self-sovereign identity</span>}
      </span>
    </Link>
  );
};
