import React from "react";
import { AppearancePanel } from "./AppearancePanel.tsx";
import { VideoBackdrop } from "./VideoBackdrop.tsx";
import {
  AppearanceContext,
  DEFAULT_APPEARANCE,
  applyAppearance,
  effectiveBackdrop,
  readAppearance,
  storeAppearance,
  type Appearance,
} from "./appearance.ts";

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

  // One backdrop for both themes; app.css sets the overlay per theme and page density.
  const showVideo = activeBackdrop === "video";
  const showScene = activeBackdrop !== "plain" && activeBackdrop !== "video";

  return (
    <AppearanceContext.Provider value={value}>
      {showVideo && <VideoBackdrop paused={videoPaused} />}
      {showScene && <div className="ssi-scene" aria-hidden="true" />}
      {children}
      <AppearancePanel />
    </AppearanceContext.Provider>
  );
};
