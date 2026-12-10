import React from "react";

/**
 * Live "cinematic" backdrop drawn on a canvas behind every page: a slow camera
 * drift through a 3-D trust network (nodes and links), verification pulses
 * travelling along links, soft light orbs, a passing light sweep, film grain and
 * a vignette. It plays like a looping background video but is generated in the
 * browser, so it needs no media file and follows the chosen accent colour.
 *
 * - prefers-reduced-motion: one still frame, no animation.
 * - Paused while the tab is hidden; capped at 30 fps and 1.5x pixel density.
 * - Purely decorative: aria-hidden, no pointer events.
 */

interface Node3 { x: number; y: number; z: number; vx: number; vy: number; vz: number; r: number; tw: number }
interface Pulse { a: number; b: number; t: number; speed: number }
type Rgb = [number, number, number];

const NODE_COUNT = 96;
const DEPTH = 1400;
const LINK_DISTANCE = 230;
const FRAME_MS = 1000 / 30;

function readAccent(): Rgb {
  const probe = document.createElement("span");
  probe.style.color = "var(--tblr-primary)";
  probe.style.display = "none";
  document.body.appendChild(probe);
  const match = getComputedStyle(probe).color.match(/\d+(\.\d+)?/g);
  probe.remove();
  if (!match || match.length < 3) return [99, 102, 241];
  return [Number(match[0]), Number(match[1]), Number(match[2])];
}

function rgba([r, g, b]: Rgb, a: number): string {
  return `rgba(${r | 0},${g | 0},${b | 0},${a.toFixed(3)})`;
}

function mix(a: Rgb, b: Rgb, t: number): Rgb {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
}

function makeGrain(): HTMLCanvasElement {
  const tile = document.createElement("canvas");
  tile.width = 160;
  tile.height = 160;
  const ctx = tile.getContext("2d");
  if (!ctx) return tile;
  const image = ctx.createImageData(tile.width, tile.height);
  for (let i = 0; i < image.data.length; i += 4) {
    const v = Math.random() * 255;
    image.data[i] = v;
    image.data[i + 1] = v;
    image.data[i + 2] = v;
    image.data[i + 3] = Math.random() < 0.5 ? 14 : 0;
  }
  ctx.putImageData(image, 0, 0);
  return tile;
}

function seedNodes(): Node3[] {
  return Array.from({ length: NODE_COUNT }, () => ({
    x: (Math.random() - 0.5) * 2200,
    y: (Math.random() - 0.5) * 1400,
    z: Math.random() * DEPTH,
    vx: (Math.random() - 0.5) * 0.12,
    vy: (Math.random() - 0.5) * 0.12,
    vz: (Math.random() - 0.5) * 0.12,
    r: 1 + Math.random() * 1.8,
    tw: Math.random() * Math.PI * 2,
  }));
}

export const CinematicBackdrop: React.FC<{ mode: "dark" | "light"; accentKey: string }> = ({ mode, accentKey }) => {
  const canvasRef = React.useRef<HTMLCanvasElement>(null);

  React.useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return undefined;

    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const dark = mode === "dark";
    const accent = readAccent();
    const teal: Rgb = [45, 212, 191];
    const violet: Rgb = [168, 85, 247];
    const base: Rgb = dark ? [7, 8, 11] : [247, 247, 248];
    const modeStrength = dark ? 1 : 0.45;
    // Full scene on public pages; a calm, dimmer scene behind workspace content.
    const targetIntensity = () => (document.documentElement.dataset.ssiArea === "public" ? 1 : 0.42);
    let intensity = targetIntensity();
    let strength = modeStrength * intensity;
    const grain = makeGrain();
    const grainPattern = ctx.createPattern(grain, "repeat");
    const nodes = seedNodes();
    const pulses: Pulse[] = [];

    let width = 0;
    let height = 0;
    let dpr = 1;
    let frame = 0;
    let last = 0;
    let frameMs = FRAME_MS;
    let drawCost = 0;
    let mouseX = 0;
    let mouseY = 0;
    let camX = 0;
    let camY = 0;
    const start = performance.now();

    const resize = () => {
      dpr = Math.min(window.devicePixelRatio || 1, 1.5);
      width = window.innerWidth;
      height = window.innerHeight;
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const onPointer = (event: PointerEvent) => {
      mouseX = (event.clientX / Math.max(width, 1) - 0.5) * 2;
      mouseY = (event.clientY / Math.max(height, 1) - 0.5) * 2;
    };

    const orb = (x: number, y: number, radius: number, color: Rgb, alpha: number) => {
      const g = ctx.createRadialGradient(x, y, 0, x, y, radius);
      g.addColorStop(0, rgba(color, alpha * strength));
      g.addColorStop(1, rgba(color, 0));
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, width, height);
    };

    const draw = (now: number) => {
      const t = (now - start) / 1000;
      intensity += (targetIntensity() - intensity) * 0.06;
      strength = modeStrength * intensity;
      const fov = Math.min(width, height) * 0.9;

      // Base and atmosphere.
      const sky = ctx.createLinearGradient(0, 0, width * 0.4, height);
      sky.addColorStop(0, rgba(mix(base, accent, dark ? 0.04 : 0.03), 1));
      sky.addColorStop(1, rgba(base, 1));
      ctx.fillStyle = sky;
      ctx.fillRect(0, 0, width, height);

      ctx.globalCompositeOperation = dark ? "lighter" : "source-over";
      orb(width * (0.22 + 0.08 * Math.sin(t * 0.07)), height * (0.18 + 0.06 * Math.cos(t * 0.05)), Math.max(width, height) * 0.55, accent, 0.16);
      orb(width * (0.84 + 0.05 * Math.cos(t * 0.06)), height * (0.22 + 0.07 * Math.sin(t * 0.08)), Math.max(width, height) * 0.42, teal, 0.07);
      orb(width * (0.68 + 0.07 * Math.sin(t * 0.045)), height * (0.92 + 0.04 * Math.cos(t * 0.07)), Math.max(width, height) * 0.5, violet, 0.08);

      // Camera: slow dolly plus a little pointer parallax.
      camX += ((mouseX * 60 + Math.sin(t * 0.05) * 120) - camX) * 0.03;
      camY += ((mouseY * 40 + Math.cos(t * 0.04) * 70) - camY) * 0.03;
      const yaw = t * 0.018;
      const cos = Math.cos(yaw);
      const sin = Math.sin(yaw);

      const projected: Array<{ x: number; y: number; s: number; depth: number } | null> = nodes.map((n) => {
        if (!reduced) {
          n.x += n.vx; n.y += n.vy; n.z += n.vz - 0.35;
          if (n.z < 1) n.z += DEPTH;
          if (n.z > DEPTH) n.z -= DEPTH;
          if (Math.abs(n.x) > 1300) n.vx *= -1;
          if (Math.abs(n.y) > 800) n.vy *= -1;
        }
        const rx = n.x * cos - (n.z - DEPTH / 2) * sin;
        const rz = n.x * sin + (n.z - DEPTH / 2) * cos + DEPTH / 2;
        if (rz < 40) return null;
        const s = fov / rz;
        return { x: width / 2 + (rx - camX) * s, y: height / 2 + (n.y - camY) * s, s, depth: rz };
      });

      // Links.
      ctx.lineWidth = 1;
      for (let i = 0; i < nodes.length; i += 1) {
        const p = projected[i];
        if (!p) continue;
        for (let j = i + 1; j < nodes.length; j += 1) {
          const q = projected[j];
          if (!q) continue;
          const dx = nodes[i].x - nodes[j].x;
          const dy = nodes[i].y - nodes[j].y;
          const dz = nodes[i].z - nodes[j].z;
          const d = Math.sqrt(dx * dx + dy * dy + dz * dz);
          if (d > LINK_DISTANCE) continue;
          const fade = (1 - d / LINK_DISTANCE) * Math.min(1, 700 / ((p.depth + q.depth) / 2));
          ctx.strokeStyle = rgba(mix(accent, [255, 255, 255], 0.35), 0.3 * fade * strength);
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.stroke();
          if (!reduced && intensity > 0.7 && pulses.length < 10 && Math.random() < 0.0009) pulses.push({ a: i, b: j, t: 0, speed: 0.006 + Math.random() * 0.01 });
        }
      }

      // Verification pulses travelling along links.
      for (let k = pulses.length - 1; k >= 0; k -= 1) {
        const pulse = pulses[k];
        pulse.t += pulse.speed;
        const p = projected[pulse.a];
        const q = projected[pulse.b];
        if (!p || !q || pulse.t >= 1) { pulses.splice(k, 1); continue; }
        const x = p.x + (q.x - p.x) * pulse.t;
        const y = p.y + (q.y - p.y) * pulse.t;
        const r = 10 * Math.max(p.s, 0.4);
        const g = ctx.createRadialGradient(x, y, 0, x, y, r);
        g.addColorStop(0, rgba(teal, 0.9 * strength));
        g.addColorStop(1, rgba(teal, 0));
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.arc(x, y, r, 0, Math.PI * 2);
        ctx.fill();
      }

      // Nodes: crisp points with a small halo (no large glowing blobs behind content).
      for (let i = 0; i < nodes.length; i += 1) {
        const p = projected[i];
        if (!p) continue;
        const n = nodes[i];
        const near = Math.min(1, 900 / p.depth);
        const twinkle = 0.7 + 0.3 * Math.sin(t * 1.1 + n.tw);
        const r = Math.max(0.6, n.r * p.s * 0.75);
        const halo = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, r * 4);
        halo.addColorStop(0, rgba(accent, 0.22 * near * strength));
        halo.addColorStop(1, rgba(accent, 0));
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r * 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = rgba(mix(accent, [255, 255, 255], 0.75), 0.75 * near * twinkle * strength);
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.fill();
      }

      // A slow diagonal light sweep, like a lens passing a light source.
      const sweep = ((t * 0.035) % 1.6) - 0.3;
      const sx = width * sweep;
      const beam = ctx.createLinearGradient(sx - width * 0.25, 0, sx + width * 0.25, height);
      beam.addColorStop(0, rgba([255, 255, 255], 0));
      beam.addColorStop(0.5, rgba(mix(accent, [255, 255, 255], 0.7), 0.035 * strength));
      beam.addColorStop(1, rgba([255, 255, 255], 0));
      ctx.fillStyle = beam;
      ctx.fillRect(0, 0, width, height);

      ctx.globalCompositeOperation = "source-over";

      // Film grain (shifted each frame) and vignette.
      if (grainPattern && dark) {
        ctx.save();
        ctx.translate((Math.random() * 160) | 0, (Math.random() * 160) | 0);
        ctx.fillStyle = grainPattern;
        ctx.fillRect(-160, -160, width + 320, height + 320);
        ctx.restore();
      }
      const vignette = ctx.createRadialGradient(width / 2, height / 2, Math.min(width, height) * 0.35, width / 2, height / 2, Math.max(width, height) * 0.8);
      vignette.addColorStop(0, rgba(base, 0));
      vignette.addColorStop(1, rgba(base, dark ? 0.78 : 0.5));
      ctx.fillStyle = vignette;
      ctx.fillRect(0, 0, width, height);
    };

    const loop = (now: number) => {
      frame = requestAnimationFrame(loop);
      if (document.hidden || now - last < frameMs) return;
      last = now;
      const before = performance.now();
      draw(now);
      // Adaptive quality: on a slow machine drop to 15 fps instead of stalling the UI.
      drawCost = drawCost * 0.9 + (performance.now() - before) * 0.1;
      frameMs = drawCost > 14 ? FRAME_MS * 2 : FRAME_MS;
      canvas.dataset.drawMs = drawCost.toFixed(1);
    };

    resize();
    window.addEventListener("resize", resize);
    if (reduced) {
      draw(start + 12000);
    } else {
      window.addEventListener("pointermove", onPointer, { passive: true });
      frame = requestAnimationFrame(loop);
    }
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointer);
    };
  }, [mode, accentKey]);

  return <canvas ref={canvasRef} className="ssi-cinematic" aria-hidden="true" />;
};
