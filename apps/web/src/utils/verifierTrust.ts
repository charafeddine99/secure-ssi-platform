/**
 * QR relay defence (WP-33, owner decision A + C).
 *
 * A: the verifier hands out a same-device link by default; a QR code is for a screen the verifier controls.
 * C: before consent the wallet shows what the trust registry says about the verifier and warns when the
 *    site the holder came from is not the verifier's registered domain.
 *
 * The server decides trust (`verifierTrust` on the holder request). This module only turns that answer and
 * the way the holder arrived into warnings. Anything unknown is treated as untrusted.
 */

export type VerifierTrustStatus = "REGISTERED" | "NOT_ACTIVE" | "NOT_REGISTERED" | "UNKNOWN";

export interface VerifierTrust {
  status: VerifierTrustStatus;
  name: string | null;
  officialDomain: string | null;
  organizationId: string | null;
}

/** How the holder reached the consent page. */
export type Arrival =
  | { via: "link"; fromHost: string | null } // opened a same-device link; fromHost from document.referrer
  | { via: "qr" }                             // phone camera on a verifier's QR code
  | { via: "scan" }                           // scanned or pasted inside the wallet
  | { via: "unknown" };

export interface TrustWarning {
  id: "not-registered" | "not-active" | "unknown" | "domain-mismatch" | "no-origin" | "cross-device";
  title: string;
  text: string;
  /** A strong warning needs an extra, explicit acknowledgement before Approve is enabled. */
  strong: boolean;
}

const STATUSES: readonly VerifierTrustStatus[] = ["REGISTERED", "NOT_ACTIVE", "NOT_REGISTERED", "UNKNOWN"];
const HOST = /^[a-z0-9.-]{1,253}$/;

function host(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase().replace(/\.$/, "");
  return HOST.test(cleaned) && cleaned.includes(".") ? cleaned : null;
}

export function parseVerifierTrust(value: unknown): VerifierTrust {
  const raw = value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
  const status = STATUSES.includes(raw.status as VerifierTrustStatus) ? raw.status as VerifierTrustStatus : "UNKNOWN";
  return {
    status,
    name: typeof raw.name === "string" && raw.name.trim() ? raw.name.trim().slice(0, 200) : null,
    officialDomain: host(raw.officialDomain),
    organizationId: typeof raw.organizationId === "string" ? raw.organizationId : null,
  };
}

/** True when the visited host is the registered domain or one of its subdomains. */
export function hostMatchesDomain(visited: string, domain: string): boolean {
  const a = host(visited);
  const b = host(domain);
  return Boolean(a && b && (a === b || a.endsWith(`.${b}`)));
}

/** Host of the page that linked here, if the browser told us (Referrer-Policy keeps the origin cross-site). */
export function referrerHost(referrer: string, ownOrigin: string): string | null {
  if (!referrer) return null;
  try {
    const url = new URL(referrer);
    if (url.origin === ownOrigin) return null; // our own pages say nothing about the verifier
    if (url.protocol !== "https:" && url.protocol !== "http:") return null;
    return host(url.hostname);
  } catch {
    return null;
  }
}

/** Reads `via` (set by the link the verifier hands out) and the referrer; anything else counts as a QR code. */
export function arrivalFromHandoff(via: string | null, referrer: string, ownOrigin: string): Arrival {
  if (via === "link") return { via: "link", fromHost: referrerHost(referrer, ownOrigin) };
  return { via: "qr" };
}

export function arrivalToQuery(arrival: Arrival): string {
  if (arrival.via === "link") return arrival.fromHost ? `&via=link&from=${encodeURIComponent(arrival.fromHost)}` : "&via=link";
  return arrival.via === "unknown" ? "" : `&via=${arrival.via}`;
}

export function arrivalFromQuery(params: URLSearchParams): Arrival {
  const via = params.get("via");
  if (via === "link") return { via: "link", fromHost: host(params.get("from")) };
  if (via === "qr" || via === "scan") return { via };
  return { via: "unknown" };
}

export function trustWarnings(trust: VerifierTrust, arrival: Arrival): TrustWarning[] {
  const warnings: TrustWarning[] = [];
  if (trust.status === "NOT_REGISTERED") {
    warnings.push({ id: "not-registered", strong: true, title: "This verifier is not in the trust registry",
      text: "The platform has not verified who is asking. Continue only if you know this verifier and expected this request." });
  } else if (trust.status === "NOT_ACTIVE") {
    warnings.push({ id: "not-active", strong: true, title: "This verifier is suspended or not approved",
      text: "The trust registry lists this organization, but it may not verify credentials now. Do not share unless you are sure." });
  } else if (trust.status === "UNKNOWN") {
    warnings.push({ id: "unknown", strong: true, title: "The verifier could not be checked",
      text: "The trust registry could not be read. Try again later, or continue only if you are sure who is asking." });
  }
  if (arrival.via === "link") {
    if (arrival.fromHost && trust.officialDomain && !hostMatchesDomain(arrival.fromHost, trust.officialDomain)) {
      warnings.push({ id: "domain-mismatch", strong: true, title: "The site you came from is not this verifier",
        text: `You opened this request from ${arrival.fromHost}, but it belongs to ${trust.name ?? "a verifier"} (${trust.officialDomain}). Someone may be passing on another organization's request. Do not share unless you expected it.` });
    } else if (!arrival.fromHost) {
      warnings.push({ id: "no-origin", strong: false, title: "Where this link came from is unknown",
        text: "Your browser did not say which site sent you here. Make sure you started this request on the verifier's own site." });
    }
  } else {
    warnings.push({ id: "cross-device", strong: false, title: "Request from another screen",
      text: "Continue only if you scanned this code yourself, just now, on the verifier's own screen. Never answer a code sent to you in a message or shown on another website." });
  }
  return warnings;
}

/** A: the link a verifier puts on its own site or app; the holder opens it on the same device. */
export function sameDeviceLink(sessionId: string, handoffUri: string | null, ownOrigin: string): string {
  const base = handoffUri ?? `${ownOrigin}/wallet/present?request=${encodeURIComponent(sessionId)}`;
  return `${base}${base.includes("?") ? "&" : "?"}via=link`;
}
