/**
 * Pointer-following light for cards (bento "glow border" pattern): sets
 * --mx/--my on the card under the pointer; premium.css draws a soft spotlight
 * and a lit 1px edge from them. One passive listener for the whole app.
 */
const GLOW_TARGETS = ".card, .ssi-auth-form, .pm-steps li, .pm-cta, .pm-glass, .border.rounded.p-3, .form-selectgroup-boxes .form-selectgroup-label";

export function installCardGlow(): () => void {
  if (typeof window === "undefined" || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return () => {};
  let frame = 0;
  let last: PointerEvent | null = null;
  const apply = () => {
    frame = 0;
    const event = last;
    if (!event || !(event.target instanceof Element)) return;
    const card = event.target.closest<HTMLElement>(GLOW_TARGETS);
    if (!card) return;
    const box = card.getBoundingClientRect();
    card.style.setProperty("--mx", `${event.clientX - box.left}px`);
    card.style.setProperty("--my", `${event.clientY - box.top}px`);
  };
  const onMove = (event: PointerEvent) => {
    if (event.pointerType !== "mouse") return;
    last = event;
    if (!frame) frame = requestAnimationFrame(apply);
  };
  window.addEventListener("pointermove", onMove, { passive: true });
  return () => {
    window.removeEventListener("pointermove", onMove);
    if (frame) cancelAnimationFrame(frame);
  };
}
