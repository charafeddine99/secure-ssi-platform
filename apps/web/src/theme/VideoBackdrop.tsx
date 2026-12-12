import React from "react";
import platformBackgroundVideo from "../pages/public/v1.mp4";
import backdropPoster from "../assets/media/backdrop-poster.jpg";
import { useStillPreference } from "./backdropMotion.ts";

/**
 * The one ambient background for every page, in dark and light mode.
 * Muted, looping and decorative. The still poster shows while the video loads,
 * when it fails, under prefers-reduced-motion and when the browser asks to save data.
 * Overlay strength per theme and per page density lives in app.css
 * (html[data-bs-theme] x html[data-ssi-intensity]).
 */

export const VideoBackdrop: React.FC<{ paused: boolean }> = ({ paused }) => {
  const videoRef = React.useRef<HTMLVideoElement>(null);
  const still = useStillPreference();
  const [failed, setFailed] = React.useState(false);
  const showVideo = !still && !failed;

  React.useEffect(() => {
    const video = videoRef.current;
    if (!video) return undefined;
    video.defaultMuted = true;
    video.muted = true;

    const syncPlayback = () => {
      if (paused || document.hidden) {
        video.pause();
        return;
      }
      void video.play().catch(() => {
        // Autoplay refused: the poster stays visible behind the paused video.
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
  }, [paused, showVideo]);

  return (
    <div
      className="ssi-video-backdrop d-print-none"
      aria-hidden="true"
      data-state={showVideo ? "video" : "poster"}
      style={{ "--ssi-backdrop-poster": `url("${backdropPoster}")` } as React.CSSProperties}
    >
      {showVideo && (
        <video
          ref={videoRef}
          className="ssi-video-backdrop-media"
          src={platformBackgroundVideo}
          poster={backdropPoster}
          autoPlay
          loop
          muted
          playsInline
          preload="auto"
          aria-hidden="true"
          tabIndex={-1}
          onError={() => setFailed(true)}
        />
      )}
      <div className="ssi-video-backdrop-scrim" />
    </div>
  );
};
