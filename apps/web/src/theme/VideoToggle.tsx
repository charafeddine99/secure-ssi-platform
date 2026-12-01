import React from "react";
import { IconPlayerPause, IconPlayerPlay } from "@tabler/icons-react";
import { useAppearance } from "./appearance.ts";

/** Pause/play toggle for the dark-mode background video. */
export const VideoToggle: React.FC<{ className?: string }> = ({ className }) => {
  const { appearance, activeBackdrop, videoPaused, toggleVideoPaused, prefersReducedMotion } = useAppearance();

  if (appearance.mode !== "dark" || activeBackdrop !== "video") {
    return null;
  }

  const effectivePaused = videoPaused || prefersReducedMotion;
  const label = prefersReducedMotion
    ? "Background video paused (reduced motion enabled)"
    : "Pause background video";
  const tooltip = prefersReducedMotion
    ? "Background video disabled by reduced motion"
    : effectivePaused
      ? "Play background video"
      : "Pause background video";

  return (
    <button
      type="button"
      className={["btn btn-icon ssi-video-toggle", className ?? ""].filter(Boolean).join(" ")}
      onClick={toggleVideoPaused}
      disabled={prefersReducedMotion}
      aria-label={label}
      aria-pressed={effectivePaused}
      title={tooltip}
    >
      {effectivePaused
        ? <IconPlayerPlay size={20} aria-hidden="true" />
        : <IconPlayerPause size={20} aria-hidden="true" />}
    </button>
  );
};
