import React from "react";
import platformBackgroundVideo from "../pages/public/v1.mp4";
import { AppearancePanel } from "./AppearancePanel.tsx";
import {
  AppearanceContext,
  DEFAULT_APPEARANCE,
  applyAppearance,
  effectiveBackdrop,
  readAppearance,
  readVideoPaused,
  storeAppearance,
  storeVideoPaused,
  type Appearance,
} from "./appearance.ts";

function readReducedMotion(): boolean {
  try {
    return globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  } catch {
    return false;
  }
}

const VideoBackdrop: React.FC<{ paused: boolean; reducedMotion: boolean }> = ({ paused, reducedMotion }) => {
  const videoRef = React.useRef<HTMLVideoElement>(null);

  React.useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.defaultMuted = true;
    video.muted = true;

    const syncPlayback = () => {
      if (reducedMotion || paused || document.hidden) {
        video.pause();
        return;
      }
      void video.play().catch(() => {
        // Autoplay may be blocked by browser policy; flat dark gradient fallback remains visible.
      });
    };

    syncPlayback();
    document.addEventListener("visibilitychange", syncPlayback);
    return () => document.removeEventListener("visibilitychange", syncPlayback);
  }, [paused, reducedMotion]);

  return (
    <div className="ssi-video-backdrop d-print-none" aria-hidden="true">
      {!reducedMotion && (
        <video
          ref={videoRef}
          className="ssi-video-backdrop-media"
          src={platformBackgroundVideo}
          loop
          muted
          playsInline
          preload="none"
          aria-hidden="true"
          tabIndex={-1}
        />
      )}
      <div className="ssi-video-backdrop-scrim" />
    </div>
  );
};

export const AppearanceProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [appearance, setAppearance] = React.useState<Appearance>(readAppearance);
  const [panelOpen, setPanelOpen] = React.useState(false);
  const [videoPaused, setVideoPausedState] = React.useState<boolean>(readVideoPaused);
  const [prefersReducedMotion, setPrefersReducedMotion] = React.useState<boolean>(readReducedMotion);

  React.useLayoutEffect(() => {
    applyAppearance(appearance);
    storeAppearance(appearance);
  }, [appearance]);

  React.useEffect(() => {
    storeVideoPaused(videoPaused);
  }, [videoPaused]);

  React.useEffect(() => {
    const mediaQuery = globalThis.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!mediaQuery) return;
    const onChange = () => setPrefersReducedMotion(mediaQuery.matches);
    onChange();
    mediaQuery.addEventListener?.("change", onChange);
    return () => mediaQuery.removeEventListener?.("change", onChange);
  }, []);

  const activeBackdrop = effectiveBackdrop(appearance);

  const setVideoPaused = React.useCallback((paused: boolean) => {
    setVideoPausedState(paused);
  }, []);

  const toggleVideoPaused = React.useCallback(() => {
    setVideoPausedState((current) => !current);
  }, []);

  const value = React.useMemo(() => ({
    appearance,
    activeBackdrop,
    update: (patch: Partial<Appearance>) => setAppearance((current) => ({ ...current, ...patch })),
    reset: () => setAppearance(DEFAULT_APPEARANCE),
    panelOpen,
    setPanelOpen,
    videoPaused,
    setVideoPaused,
    toggleVideoPaused,
    prefersReducedMotion,
  }), [appearance, activeBackdrop, panelOpen, videoPaused, setVideoPaused, toggleVideoPaused, prefersReducedMotion]);

  const showVideo = appearance.mode === "dark" && activeBackdrop === "video";
  const showScene = appearance.mode === "dark" && activeBackdrop !== "plain" && activeBackdrop !== "video";

  return (
    <AppearanceContext.Provider value={value}>
      {showVideo && <VideoBackdrop paused={videoPaused} reducedMotion={prefersReducedMotion} />}
      {showScene && <div className="ssi-scene" aria-hidden="true" />}
      {children}
      <AppearancePanel />
    </AppearanceContext.Provider>
  );
};
