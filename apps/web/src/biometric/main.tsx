import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource-variable/inter";
import "@tabler/core/dist/css/tabler.min.css";
import "../styles/app.css";
import { PrototypeApp } from "./PrototypeApp.tsx";

// Off unless the build enabled it; the production build does not even emit this page then.
const enabled = import.meta.env.VITE_FACE_PROTOTYPE_ENABLED === "true";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {enabled ? <PrototypeApp /> : <main className="container-tight py-4"><p>This prototype is turned off.</p></main>}
  </StrictMode>,
);
