import React from "react";
import { IconPlayerPause, IconPlayerPlay } from "@tabler/icons-react";
import { useAppearance } from "./appearance.ts";
import { useBackdropCanPlay } from "./backdropMotion.ts";

/** Pause/play toggle for the shared background video (both themes). */
export const VideoToggle: React.FC<{ className?: string }> = ({ className }) => {
  const { activeBackdrop, videoPaused, toggleVideoPaused } = useAppearance();
  const canPlay = useBackdropCanPlay();

  if (activeBackdrop !== "video" || !canPlay) {
    return null;
  }

  return (
    <button
      type="button"
      className={["btn btn-icon ssi-video-toggle", className ?? ""].filter(Boolean).join(" ")}
      onClick={toggleVideoPaused}
      aria-label="Pause background video"
      aria-pressed={videoPaused}
      title={videoPaused ? "Play background video" : "Pause background video"}
    >
      {videoPaused
        ? <IconPlayerPlay size={20} aria-hidden="true" />
        : <IconPlayerPause size={20} aria-hidden="true" />}
    </button>
  );
};
