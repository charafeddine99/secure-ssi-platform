import React from "react";
import { ModeToggle } from "./ModeToggle.tsx";
import { VideoToggle } from "./VideoToggle.tsx";

/**
 * Theme and video controls for the stand-alone pages that have no top bar
 * (sign-up, e-mail confirmation, password reset, legal texts), so the
 * dark/light switch is reachable on every route.
 */
export const ThemeCorner: React.FC = () => (
  <div className="ssi-theme-corner d-print-none" role="group" aria-label="Display settings">
    <VideoToggle className="btn-ghost-secondary" />
    <ModeToggle className="btn-ghost-secondary" />
  </div>
);
