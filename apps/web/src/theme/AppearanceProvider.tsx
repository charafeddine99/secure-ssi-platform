import React from "react";
import platformBackgroundVideo from "../pages/public/v1.mp4";
import { AppearancePanel } from "./AppearancePanel.tsx";
import {
  AppearanceContext,
  DEFAULT_APPEARANCE,
  applyAppearance,
  effectiveBackdrop,
  readAppearance,
  storeAppearance,
  type Appearance,
} from "./appearance.ts";

const VideoBackdrop: React.FC<{ paused: boolean }> = ({ paused }) => {
  const videoRef = React.useRef<HTMLVideoElement>(null);

  React.useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    video.defaultMuted = true;
    video.muted = true;

    const syncPlayback = () => {
      if (paused || document.hidden) {
        video.pause();
        return;
      }
      void video.play().catch(() => {
        // Fallback dark gradient remains visible if browser blocks autoplay.
      });
    };

    syncPlayback();
    video.addEventListener("loadeddata", syncPlayback);
    video.addEventListener("canplay", syncPlayback);
    document.addEventListener("visibilitychange", syncPlayback);
    return () => {
      video.removeEventListener("loadeddata", syncPlayback);
      video.removeEventListener("canplay", syncPlayback);
      document.removeEventListener("visibilitychange", syncPlayback);
    };
  }, [paused]);

  return (
    <div className="ssi-video-backdrop d-print-none" aria-hidden="true">
      <video
        ref={videoRef}
        className="ssi-video-backdrop-media"
        src={platformBackgroundVideo}
        autoPlay
        loop
        muted
        playsInline
        preload="auto"
        aria-hidden="true"
        tabIndex={-1}
      />
      <div className="ssi-video-backdrop-scrim" />
    </div>
  );
};

export const AppearanceProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [appearance, setAppearance] = React.useState<Appearance>(readAppearance);
  const [panelOpen, setPanelOpen] = React.useState(false);
  const [videoPaused, setVideoPausedState] = React.useState(false);

  React.useLayoutEffect(() => {
    applyAppearance(appearance);
    storeAppearance(appearance);
  }, [appearance]);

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
  }), [appearance, activeBackdrop, panelOpen, videoPaused, setVideoPaused, toggleVideoPaused]);

  const showVideo = appearance.mode === "dark" && activeBackdrop === "video";
  const showScene = appearance.mode === "dark" && activeBackdrop !== "plain" && activeBackdrop !== "video";

  return (
    <AppearanceContext.Provider value={value}>
      {showVideo && <VideoBackdrop paused={videoPaused} />}
      {showScene && <div className="ssi-scene" aria-hidden="true" />}
      {children}
      <AppearancePanel />
    </AppearanceContext.Provider>
  );
};
