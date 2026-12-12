import React from "react";

/**
 * Viewer appearance preferences, applied as Tabler theme attributes on <html>
 * (data-bs-theme, data-bs-theme-primary, data-bs-theme-base) plus the Secure SSI
 * background and corner-radius attributes. Stored per browser only.
 */
export type ColorMode = "dark" | "light";
export type PrimaryColor = "indigo" | "blue" | "azure" | "teal" | "purple" | "green" | "orange" | "red";
export type BasePalette = "slate" | "zinc" | "gray" | "neutral" | "stone";
export type Radius = "sharp" | "default" | "round";
export type Backdrop = "video" | "aurora" | "network" | "grid" | "plain";

export interface Appearance {
  mode: ColorMode;
  primary: PrimaryColor;
  base: BasePalette;
  radius: Radius;
  backdrop: Backdrop;
}

export const DEFAULT_APPEARANCE: Appearance = {
  mode: "dark",
  primary: "indigo",
  base: "slate",
  radius: "default",
  backdrop: "video",
};

export const PRIMARY_OPTIONS: PrimaryColor[] = ["indigo", "blue", "azure", "teal", "purple", "green", "orange", "red"];
export const BASE_OPTIONS: BasePalette[] = ["slate", "zinc", "gray", "neutral", "stone"];
export const RADIUS_OPTIONS: Array<{ value: Radius; label: string }> = [
  { value: "sharp", label: "Sharp" },
  { value: "default", label: "Default" },
  { value: "round", label: "Round" },
];
export const BACKDROP_OPTIONS: Array<{ value: Backdrop; label: string }> = [
  { value: "video", label: "Video" },
  { value: "aurora", label: "Aurora" },
  { value: "network", label: "Trust network" },
  { value: "grid", label: "Grid" },
  { value: "plain", label: "Plain" },
];

// v3: the ambient video background (v1.mp4) applies once to everyone as the default backdrop.
const STORAGE_KEY = "ssi_appearance_v3";

function isOneOf<T extends string>(value: unknown, options: readonly T[]): value is T {
  return typeof value === "string" && (options as readonly string[]).includes(value);
}

/** The saved backdrop applies in both themes; light mode only changes its overlay (app.css). */
export function effectiveBackdrop(value: Pick<Appearance, "mode" | "backdrop">): Backdrop {
  return value.backdrop;
}

export function readAppearance(): Appearance {
  try {
    const raw = globalThis.localStorage?.getItem(STORAGE_KEY);
    if (!raw) return DEFAULT_APPEARANCE;
    const parsed = JSON.parse(raw) as Partial<Record<keyof Appearance, unknown>>;
    return {
      mode: isOneOf(parsed.mode, ["dark", "light"] as const) ? parsed.mode : DEFAULT_APPEARANCE.mode,
      primary: isOneOf(parsed.primary, PRIMARY_OPTIONS) ? parsed.primary : DEFAULT_APPEARANCE.primary,
      base: isOneOf(parsed.base, BASE_OPTIONS) ? parsed.base : DEFAULT_APPEARANCE.base,
      radius: isOneOf(parsed.radius, RADIUS_OPTIONS.map((o) => o.value)) ? parsed.radius : DEFAULT_APPEARANCE.radius,
      backdrop: isOneOf(parsed.backdrop, BACKDROP_OPTIONS.map((o) => o.value)) ? parsed.backdrop : DEFAULT_APPEARANCE.backdrop,
    };
  } catch {
    return DEFAULT_APPEARANCE;
  }
}

export function storeAppearance(value: Appearance): void {
  try {
    globalThis.localStorage?.setItem(STORAGE_KEY, JSON.stringify(value));
  } catch {
    // Storage can be unavailable (private mode); the choice then lasts for this page only.
  }
}

export function applyAppearance(value: Appearance): void {
  const root = document.documentElement;
  root.setAttribute("data-bs-theme", value.mode);
  root.setAttribute("data-bs-theme-primary", value.primary);
  root.setAttribute("data-bs-theme-base", value.base);
  root.setAttribute("data-ssi-radius", value.radius);
  root.setAttribute("data-ssi-backdrop", effectiveBackdrop(value));
}

export type ArtArea = "public" | "wallet" | "issuer" | "verifier" | "guardian" | "admin";

/** Picks the background illustration for the current workspace from the route. */
export function areaForPath(pathname: string): ArtArea {
  if (pathname.startsWith("/guardian")) return "guardian";
  if (pathname.startsWith("/wallet") || pathname.startsWith("/credentials") || pathname.startsWith("/consent")) return "wallet";
  if (pathname.startsWith("/issuer")) return "issuer";
  if (pathname.startsWith("/verifier")) return "verifier";
  if (pathname.startsWith("/admin")) return "admin";
  return "public";
}

/** Sets html[data-ssi-area] so the header band and page scene show the matching illustration. */
export function useArtArea(area: ArtArea): void {
  React.useEffect(() => {
    document.documentElement.setAttribute("data-ssi-area", area);
  }, [area]);
}

/**
 * How strongly the shared backdrop shows. Public and sign-in pages are "vivid";
 * signed-in workspaces (tables, forms, dashboards) are "calm" so data stays easy to read.
 */
export type BackdropIntensity = "vivid" | "calm";

const CALM_PATHS = ["/wallet", "/credentials", "/consent", "/issuer", "/verifier", "/guardian", "/admin", "/account", "/organizations"];

export function intensityForPath(pathname: string): BackdropIntensity {
  return CALM_PATHS.some((path) => pathname === path || pathname.startsWith(`${path}/`)) ? "calm" : "vivid";
}

/** Sets html[data-ssi-intensity] and html[data-ssi-area] from the current route, on every page. */
export function useRouteBackdrop(pathname: string): void {
  React.useLayoutEffect(() => {
    const root = document.documentElement;
    root.setAttribute("data-ssi-intensity", intensityForPath(pathname));
    root.setAttribute("data-ssi-area", areaForPath(pathname));
  }, [pathname]);
}

export interface AppearanceContextValue {
  appearance: Appearance;
  activeBackdrop: Backdrop;
  update: (patch: Partial<Appearance>) => void;
  reset: () => void;
  panelOpen: boolean;
  setPanelOpen: (open: boolean) => void;
  videoPaused: boolean;
  setVideoPaused: (paused: boolean) => void;
  toggleVideoPaused: () => void;
}

export const AppearanceContext = React.createContext<AppearanceContextValue | null>(null);

export function useAppearance(): AppearanceContextValue {
  const value = React.useContext(AppearanceContext);
  if (!value) throw new Error("useAppearance must be used inside <AppearanceProvider>.");
  return value;
}
