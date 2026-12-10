import React from "react";

/**
 * Real looping background video behind every page (public/media/backdrop.mp4).
 * Two muted <video> layers cross-fade near the end of each pass, so the loop
 * has no visible jump. Under prefers-reduced-motion only the still poster is
 * shown; playback pauses while the tab is hidden. Purely decorative.
 */
const SRC = "/media/backdrop.mp4";
const POSTER = "/media/backdrop-poster.jpg";
const FADE_S = 1.6;

export const VideoBackdrop: React.FC = () => {
  const aRef = React.useRef<HTMLVideoElement>(null);
  const bRef = React.useRef<HTMLVideoElement>(null);
  const [front, setFront] = React.useState<"a" | "b">("a");
  const reduced = React.useMemo(() => window.matchMedia("(prefers-reduced-motion: reduce)").matches, []);

  React.useEffect(() => {
    if (reduced) return undefined;
    const a = aRef.current;
    const b = bRef.current;
    if (!a || !b) return undefined;
    let current = a;
    let next = b;
    let swapping = false;
    const tick = () => {
      if (swapping || !current.duration) return;
      if (current.duration - current.currentTime <= FADE_S) {
        swapping = true;
        next.currentTime = 0;
        void next.play().catch(() => {});
        setFront(next === a ? "a" : "b");
        const finished = current;
        window.setTimeout(() => {
          finished.pause();
          [current, next] = [next, finished];
          swapping = false;
        }, FADE_S * 1000);
      }
    };
    const onVisibility = () => {
      if (document.hidden) current.pause();
      else void current.play().catch(() => {});
    };
    void a.play().catch(() => {});
    a.addEventListener("timeupdate", tick);
    b.addEventListener("timeupdate", tick);
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      a.removeEventListener("timeupdate", tick);
      b.removeEventListener("timeupdate", tick);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [reduced]);

  return (
    <div className="ssi-video-backdrop" aria-hidden="true">
      {reduced ? (
        <img className="ssi-video-layer is-front" src={POSTER} alt="" />
      ) : (
        <>
          <video ref={aRef} className={["ssi-video-layer", front === "a" ? "is-front" : ""].join(" ")} src={SRC} poster={POSTER} muted playsInline preload="auto" tabIndex={-1} />
          <video ref={bRef} className={["ssi-video-layer", front === "b" ? "is-front" : ""].join(" ")} src={SRC} muted playsInline preload="auto" tabIndex={-1} />
        </>
      )}
      <div className="ssi-video-shade" />
    </div>
  );
};
