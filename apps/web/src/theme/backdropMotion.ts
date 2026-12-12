import React from "react";

/** The background shows its still poster instead of the video under reduced motion or Save-Data. */
function prefersStill(): boolean {
  if (typeof window === "undefined") return true;
  const reduced = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false;
  const saveData = (navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData ?? false;
  return reduced || saveData;
}

export function useStillPreference(): boolean {
  const [still, setStill] = React.useState(prefersStill);
  React.useEffect(() => {
    const query = window.matchMedia?.("(prefers-reduced-motion: reduce)");
    if (!query) return undefined;
    const onChange = () => setStill(prefersStill());
    query.addEventListener("change", onChange);
    return () => query.removeEventListener("change", onChange);
  }, []);
  return still;
}

/** True when the backdrop is a moving video the viewer can pause. */
export function useBackdropCanPlay(): boolean {
  return !useStillPreference();
}
