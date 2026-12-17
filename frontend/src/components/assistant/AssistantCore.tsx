"use client";

// The core: the one living element of the interface. A dark glass lens with a
// thin ring of light whose behaviour says what the assistant is doing.
//
//   off        a dim grey ring, still
//   ready      a calm ring that breathes
//   standby    the same, with one bead of light circling: it is waiting for the wake word
//   listening  the ring follows the microphone and the centre fills with light
//   thinking   arcs turn inside the ring
//   acting     pulses leave the ring, tick marks turn around it
//   speaking   the ring follows the voice
//   waiting    amber, a slow strong breath: it needs an answer
//
// Drawn by a WebGL2 fragment shader; a Canvas 2D drawing of the same thing
// takes over where WebGL2 is missing. The animation stops while the tab or
// the canvas is not visible, and people who ask for reduced motion get a
// still picture of each state.

import React, { useEffect, useRef, useState } from "react";
import type { AssistantMood } from "@/app/live/session";
import { cn } from "@/lib/utils";

type Rgb = [number, number, number];

interface Look {
  energy: number; // brightness of the ring
  corona: number; // filaments outside the ring
  breath: number; // how far the radius breathes
  wave: number; // how much the sound level bends the ring
  arcs: number; // turning arcs inside (thinking)
  pulse: number; // rings leaving outwards (acting)
  bead: number; // the circling bead (standby)
  iris: number; // light in the centre, with the sound level
  spin: number; // radians per second
  a: Rgb;
  b: Rgb;
  source: "mic" | "out" | "none";
}

const CYAN: Rgb = [0.24, 0.9, 1.0];
const SKY: Rgb = [0.36, 0.68, 1.0];
const VIOLET: Rgb = [0.56, 0.42, 1.0];
const ORCHID: Rgb = [0.86, 0.46, 1.0];
const AMBER: Rgb = [1.0, 0.72, 0.26];
const EMBER: Rgb = [1.0, 0.5, 0.28];
const GREY: Rgb = [0.42, 0.47, 0.58];

const LOOKS: Record<AssistantMood, Look> = {
  off: { energy: 0.2, corona: 0, breath: 0, wave: 0, arcs: 0, pulse: 0, bead: 0, iris: 0, spin: 0, a: GREY, b: GREY, source: "none" },
  ready: { energy: 0.6, corona: 0.28, breath: 0.012, wave: 0, arcs: 0, pulse: 0, bead: 0, iris: 0, spin: 0.16, a: CYAN, b: VIOLET, source: "none" },
  standby: { energy: 0.72, corona: 0.36, breath: 0.02, wave: 0.22, arcs: 0, pulse: 0, bead: 1, iris: 0.15, spin: 0.24, a: CYAN, b: VIOLET, source: "mic" },
  listening: { energy: 1, corona: 0.62, breath: 0.008, wave: 1, arcs: 0, pulse: 0, bead: 0, iris: 1, spin: 0.5, a: CYAN, b: SKY, source: "mic" },
  thinking: { energy: 0.88, corona: 0.45, breath: 0.01, wave: 0, arcs: 1, pulse: 0, bead: 0, iris: 0.1, spin: 1.5, a: VIOLET, b: CYAN, source: "none" },
  acting: { energy: 0.96, corona: 0.5, breath: 0.008, wave: 0, arcs: 0.4, pulse: 1, bead: 0, iris: 0.1, spin: 0.9, a: VIOLET, b: ORCHID, source: "none" },
  speaking: { energy: 1, corona: 0.7, breath: 0.008, wave: 1, arcs: 0, pulse: 0, bead: 0, iris: 0.55, spin: 0.4, a: CYAN, b: VIOLET, source: "out" },
  waiting: { energy: 0.92, corona: 0.32, breath: 0.035, wave: 0, arcs: 0, pulse: 0, bead: 0, iris: 0.25, spin: 0.1, a: AMBER, b: EMBER, source: "none" },
};

const VERTEX = `#version 300 es
in vec2 p;
void main() { gl_Position = vec4(p, 0.0, 1.0); }`;

const FRAGMENT = `#version 300 es
precision highp float;
uniform vec2 u_res;
uniform float u_time, u_phase, u_level, u_lens;
uniform float u_energy, u_corona, u_breath, u_wave, u_arcs, u_pulse, u_bead, u_iris;
uniform vec3 u_a, u_b;
out vec4 o;

const float TAU = 6.2831853;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x), mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0.0, a = 0.5;
  for (int i = 0; i < 4; i++) { v += a * noise(p); p = p * 2.03 + 11.7; a *= 0.5; }
  return v;
}
float gauss(float d, float s) { return exp(-d * d / (2.0 * s * s)); }

void main() {
  vec2 uv = (gl_FragCoord.xy * 2.0 - u_res) / min(u_res.x, u_res.y);
  float r = length(uv);
  float ang = atan(uv.y, uv.x);
  vec2 dir = r > 0.0 ? uv / r : vec2(1.0, 0.0);
  float t = u_time;

  // The ring: a breathing radius, bent into soft lobes by the sound level.
  float lobes = 0.5 * sin(ang * 3.0 + t * 1.7) + 0.3 * sin(ang * 5.0 - t * 2.3) + 0.2 * sin(ang * 8.0 + t * 3.1);
  float R = 0.56 + u_breath * sin(t * 1.15) + u_wave * u_level * (0.035 + 0.085 * lobes);
  float d = r - R;

  vec3 col = mix(u_a, u_b, 0.5 + 0.5 * sin(ang + u_phase));
  float line = gauss(d, 0.0085);
  float bloom = 0.55 * gauss(d, 0.07) + 0.16 * exp(-abs(d) * 6.0);

  // Filaments streaming off the ring; sampled on a circle so there is no seam.
  float outside = smoothstep(0.0, 0.03, d);
  float flow = fbm(dir * 2.7 + vec2(r * 2.4 - t * 0.28, t * 0.07));
  float corona = pow(flow, 2.4) * exp(-max(d, 0.0) * 5.2) * outside * 2.6;
  float inner = exp(-max(-d, 0.0) * 10.0) * (1.0 - outside) * 0.22;

  // Thinking: three broken circles turning at different speeds.
  float arcs = 0.0;
  arcs += gauss(r - 0.41, 0.006) * smoothstep(0.15, 0.4, sin(ang * 3.0 + u_phase * 1.3));
  arcs += gauss(r - 0.30, 0.006) * smoothstep(0.0, 0.3, sin(ang * 2.0 - u_phase * 1.9 + 1.0));
  arcs += gauss(r - 0.19, 0.006) * smoothstep(0.2, 0.45, sin(ang * 5.0 + u_phase * 2.6));

  // Acting: pulses that leave the ring, and tick marks around it.
  float wave = fract(d * 3.4 - t * 0.85);
  float pulse = smoothstep(0.0, 0.05, wave) * (1.0 - smoothstep(0.05, 0.22, wave)) * exp(-max(d, 0.0) * 3.2) * outside;
  float ticks = smoothstep(0.82, 1.0, cos((ang + u_phase * 0.35) * 28.0)) * gauss(d - 0.085, 0.012);

  // Standby: one bead of light on the ring, with a short tail.
  float beadAt = t * 0.62;
  float behind = mod(beadAt - ang, TAU);
  float bead = gauss(length(uv - R * vec2(cos(beadAt), sin(beadAt))), 0.028) * 1.6
             + line * (1.0 - smoothstep(0.0, 1.5, behind)) * 0.9;

  // Light in the centre that grows with the voice.
  float iris = exp(-r * r / (0.025 + u_level * 0.14)) * (0.22 + 1.1 * u_level);

  vec3 light = col * (line * 1.5 + bloom) * u_energy;
  light += vec3(1.0) * line * 0.6 * u_energy;
  light += col * (corona * u_corona + inner) * u_energy;
  light += mix(u_b, u_a, 0.3) * arcs * u_arcs * 1.1;
  light += col * (pulse * 0.9 + ticks * 0.8) * u_pulse;
  light += (col + 0.5) * bead * u_bead;
  light += mix(u_a, vec3(1.0), 0.35) * iris * u_iris;

  // The lens: dark glass under the light, with a faint rim.
  float lens = 1.0 - smoothstep(0.915, 0.935, r);
  float rim = gauss(r - 0.918, 0.004) * 0.16;
  vec3 glass = mix(vec3(0.03, 0.045, 0.09), vec3(0.012, 0.02, 0.045), smoothstep(0.0, 0.9, length(uv - vec2(-0.25, 0.3))));
  light += vec3(0.6, 0.75, 1.0) * rim * (0.4 + u_energy);
  light *= mix(1.0, lens, 0.75);

  light += (hash(gl_FragCoord.xy + t) - 0.5) / 255.0;
  light = clamp(light, 0.0, 1.0);
  float glow = max(light.r, max(light.g, light.b));
  float lensA = lens * u_lens;
  float alpha = clamp(lensA + glow * (1.0 - lensA), 0.0, 1.0);
  o = vec4(glass * lensA * (1.0 - glow) + light, alpha);
}`;

interface Frame extends Omit<Look, "a" | "b" | "source"> {
  a: Rgb;
  b: Rgb;
  level: number;
  phase: number;
  time: number;
  lens: number;
}

interface Painter {
  kind: "webgl2" | "canvas2d";
  paint: (frame: Frame, width: number, height: number) => void;
  dispose: () => void;
}

function webglPainter(canvas: HTMLCanvasElement): Painter | null {
  const gl = canvas.getContext("webgl2", { alpha: true, premultipliedAlpha: true, antialias: false, depth: false, stencil: false });
  if (!gl) return null;
  const compile = (type: number, source: string) => {
    const shader = gl.createShader(type);
    if (!shader) return null;
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    return gl.getShaderParameter(shader, gl.COMPILE_STATUS) ? shader : null;
  };
  const vertex = compile(gl.VERTEX_SHADER, VERTEX);
  const fragment = compile(gl.FRAGMENT_SHADER, FRAGMENT);
  const program = gl.createProgram();
  if (!vertex || !fragment || !program) return null;
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
  gl.useProgram(program);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW); // one triangle over the canvas
  const position = gl.getAttribLocation(program, "p");
  gl.enableVertexAttribArray(position);
  gl.vertexAttribPointer(position, 2, gl.FLOAT, false, 0, 0);
  const u = (name: string) => gl.getUniformLocation(program, name);
  const at = {
    res: u("u_res"), time: u("u_time"), phase: u("u_phase"), level: u("u_level"), lens: u("u_lens"),
    energy: u("u_energy"), corona: u("u_corona"), breath: u("u_breath"), wave: u("u_wave"),
    arcs: u("u_arcs"), pulse: u("u_pulse"), bead: u("u_bead"), iris: u("u_iris"), a: u("u_a"), b: u("u_b"),
  };
  return {
    kind: "webgl2",
    paint(frame, width, height) {
      gl.viewport(0, 0, width, height);
      gl.uniform2f(at.res, width, height);
      gl.uniform1f(at.time, frame.time);
      gl.uniform1f(at.phase, frame.phase);
      gl.uniform1f(at.level, frame.level);
      gl.uniform1f(at.lens, frame.lens);
      gl.uniform1f(at.energy, frame.energy);
      gl.uniform1f(at.corona, frame.corona);
      gl.uniform1f(at.breath, frame.breath);
      gl.uniform1f(at.wave, frame.wave);
      gl.uniform1f(at.arcs, frame.arcs);
      gl.uniform1f(at.pulse, frame.pulse);
      gl.uniform1f(at.bead, frame.bead);
      gl.uniform1f(at.iris, frame.iris);
      gl.uniform3fv(at.a, frame.a);
      gl.uniform3fv(at.b, frame.b);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    },
    dispose() {
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
      gl.deleteShader(vertex);
      gl.deleteShader(fragment);
    },
  };
}

const css = (c: Rgb, alpha: number) => `rgba(${Math.round(c[0] * 255)},${Math.round(c[1] * 255)},${Math.round(c[2] * 255)},${alpha})`;

/** The same picture with fewer effects, for browsers without WebGL2. */
function canvasPainter(canvas: HTMLCanvasElement): Painter | null {
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const TAU = Math.PI * 2;
  return {
    kind: "canvas2d",
    paint(frame, width, height) {
      const unit = Math.min(width, height) / 2;
      const cx = width / 2;
      const cy = height / 2;
      const t = frame.time;
      ctx.clearRect(0, 0, width, height);

      // lens
      if (frame.lens > 0) {
        const glass = ctx.createRadialGradient(cx - unit * 0.25, cy - unit * 0.3, 0, cx, cy, unit * 0.93);
        glass.addColorStop(0, `rgba(8,12,24,${frame.lens})`);
        glass.addColorStop(1, `rgba(3,5,12,${frame.lens})`);
        ctx.fillStyle = glass;
        ctx.beginPath();
        ctx.arc(cx, cy, unit * 0.925, 0, TAU);
        ctx.fill();
      }
      ctx.strokeStyle = `rgba(150,190,255,${0.1 + 0.1 * frame.energy})`;
      ctx.lineWidth = Math.max(1, unit * 0.006);
      ctx.beginPath();
      ctx.arc(cx, cy, unit * 0.918, 0, TAU);
      ctx.stroke();

      const radius = (angle: number) => {
        const lobes = 0.5 * Math.sin(angle * 3 + t * 1.7) + 0.3 * Math.sin(angle * 5 - t * 2.3) + 0.2 * Math.sin(angle * 8 + t * 3.1);
        return (0.56 + frame.breath * Math.sin(t * 1.15) + frame.wave * frame.level * (0.035 + 0.085 * lobes)) * unit;
      };
      const ring = () => {
        ctx.beginPath();
        for (let i = 0; i <= 120; i++) {
          const angle = (i / 120) * TAU;
          const rr = radius(angle);
          const x = cx + Math.cos(angle) * rr;
          const y = cy - Math.sin(angle) * rr;
          if (i) ctx.lineTo(x, y);
          else ctx.moveTo(x, y);
        }
        ctx.closePath();
      };
      let stroke: CanvasGradient | string = css(frame.a, 1);
      if (typeof ctx.createConicGradient === "function") {
        const conic = ctx.createConicGradient(-frame.phase, cx, cy);
        conic.addColorStop(0, css(frame.a, 1));
        conic.addColorStop(0.5, css(frame.b, 1));
        conic.addColorStop(1, css(frame.a, 1));
        stroke = conic;
      }

      // iris
      if (frame.iris > 0.01) {
        const reach = unit * (0.25 + frame.level * 0.5);
        const iris = ctx.createRadialGradient(cx, cy, 0, cx, cy, reach);
        iris.addColorStop(0, css(frame.a, Math.min(1, (0.2 + frame.level) * frame.iris)));
        iris.addColorStop(1, css(frame.a, 0));
        ctx.fillStyle = iris;
        ctx.beginPath();
        ctx.arc(cx, cy, reach, 0, TAU);
        ctx.fill();
      }

      ctx.globalCompositeOperation = "lighter";
      ctx.strokeStyle = stroke;
      for (const [w, alpha] of [[0.16, 0.05], [0.09, 0.09], [0.045, 0.16], [0.016, 1]] as const) {
        ctx.globalAlpha = alpha * frame.energy;
        ctx.lineWidth = unit * w * (w > 0.02 ? 1 + frame.corona : 1);
        ring();
        ctx.stroke();
      }
      ctx.globalAlpha = 1;

      // thinking
      if (frame.arcs > 0.01) {
        ctx.lineWidth = unit * 0.014;
        ctx.strokeStyle = css(frame.b, frame.arcs);
        const turns: [number, number, number][] = [[0.41, 3, 1.3], [0.3, 2, -1.9], [0.19, 5, 2.6]];
        for (const [rr, count, speed] of turns) {
          for (let i = 0; i < count; i++) {
            const start = (i / count) * TAU - (frame.phase * speed) / count;
            ctx.beginPath();
            ctx.arc(cx, cy, unit * rr, start, start + (TAU / count) * 0.42);
            ctx.stroke();
          }
        }
      }

      // acting
      if (frame.pulse > 0.01) {
        for (let i = 0; i < 3; i++) {
          const travel = (t * 0.25 + i / 3) % 1;
          ctx.strokeStyle = css(frame.b, (1 - travel) * 0.55 * frame.pulse);
          ctx.lineWidth = unit * 0.012;
          ctx.beginPath();
          ctx.arc(cx, cy, unit * (0.58 + travel * 0.32), 0, TAU);
          ctx.stroke();
        }
      }

      // standby
      if (frame.bead > 0.01) {
        const angle = t * 0.62;
        const rr = radius(angle);
        const x = cx + Math.cos(angle) * rr;
        const y = cy - Math.sin(angle) * rr;
        const bead = ctx.createRadialGradient(x, y, 0, x, y, unit * 0.09);
        bead.addColorStop(0, `rgba(255,255,255,${frame.bead})`);
        bead.addColorStop(0.3, css(frame.a, 0.7 * frame.bead));
        bead.addColorStop(1, css(frame.a, 0));
        ctx.fillStyle = bead;
        ctx.beginPath();
        ctx.arc(x, y, unit * 0.09, 0, TAU);
        ctx.fill();
      }
      ctx.globalCompositeOperation = "source-over";
    },
    dispose() {
      // nothing to free
    },
  };
}

export interface AssistantCoreProps {
  mood: AssistantMood;
  /** Loudness of the microphone and the voice, read every frame. */
  levels?: () => { mic: number; out: number };
  /** How dark the glass behind the light is, 0 (none) to 1. */
  lens?: number;
  /** Frames per second to aim for: the small orb does not need 60. */
  fps?: number;
  className?: string;
}

const lerp = (from: number, to: number, k: number) => from + (to - from) * k;

export default function AssistantCore({ mood, levels, lens = 0.6, fps = 60, className }: AssistantCoreProps) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const moodRef = useRef(mood);
  const levelsRef = useRef(levels);
  const lensRef = useRef(lens);
  moodRef.current = mood;
  levelsRef.current = levels;
  lensRef.current = lens;
  const redrawRef = useRef<() => void>(() => undefined);
  // A canvas keeps the first kind of context it gave out, so falling back to
  // Canvas 2D means a new canvas element (see the key below).
  const [flat, setFlat] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let painter: Painter | null;
    if (flat) {
      painter = canvasPainter(canvas);
    } else {
      let forced = false;
      try {
        forced = localStorage.getItem("upgrade.core.renderer") === "2d";
      } catch {
        // private mode
      }
      painter = forced ? null : webglPainter(canvas);
      if (!painter) {
        setFlat(true);
        return;
      }
    }
    if (!painter) return;
    canvas.dataset.renderer = painter.kind;
    const lost = (event: Event) => {
      event.preventDefault();
      setFlat(true);
    };
    canvas.addEventListener("webglcontextlost", lost);

    const still = window.matchMedia("(prefers-reduced-motion: reduce)");
    const first = LOOKS[moodRef.current];
    const frame: Frame = { ...first, a: [...first.a], b: [...first.b], level: 0, phase: 0, time: 0, lens: lensRef.current };
    let scale = 1; // lowered when frames take too long
    let slow = 0;
    let raf = 0;
    let last = 0;
    let visible = true;
    let disposed = false;

    const size = () => {
      const ratio = Math.min(window.devicePixelRatio || 1, 2) * scale;
      const box = canvas.getBoundingClientRect();
      const width = Math.max(1, Math.min(1400, Math.round(box.width * ratio)));
      const height = Math.max(1, Math.min(1400, Math.round(box.height * ratio)));
      if (canvas.width !== width || canvas.height !== height) {
        canvas.width = width;
        canvas.height = height;
      }
    };

    const step = (now: number, dt: number) => {
      const look = LOOKS[moodRef.current];
      const ease = still.matches ? 1 : 1 - Math.exp(-dt / 0.3);
      for (const key of ["energy", "corona", "breath", "wave", "arcs", "pulse", "bead", "iris", "spin"] as const) {
        frame[key] = lerp(frame[key], look[key], ease);
      }
      for (let i = 0; i < 3; i++) {
        frame.a[i] = lerp(frame.a[i], look.a[i], ease);
        frame.b[i] = lerp(frame.b[i], look.b[i], ease);
      }
      const heard = levelsRef.current?.();
      const raw = look.source === "mic" ? (heard?.mic ?? 0) * 6 : look.source === "out" ? (heard?.out ?? 0) * 4.5 : 0;
      const target = Math.min(1, raw);
      frame.level = still.matches ? 0 : lerp(frame.level, target, target > frame.level ? 0.45 : 0.07);
      frame.lens = lensRef.current;
      if (!still.matches) {
        frame.time = now / 1000;
        frame.phase += frame.spin * dt;
      }
      size();
      painter.paint(frame, canvas.width, canvas.height);
    };

    const interval = 1000 / fps;
    const loop = (now: number) => {
      raf = 0;
      if (disposed || !visible || document.hidden || still.matches) return;
      raf = requestAnimationFrame(loop);
      const elapsed = now - last;
      if (elapsed < interval - 2) return;
      const dt = Math.min(0.1, elapsed / 1000);
      last = now;
      const before = performance.now();
      step(now, dt);
      // A weak GPU (or software rendering): draw fewer pixels rather than drop frames.
      slow = performance.now() - before > 24 ? slow + 1 : Math.max(0, slow - 1);
      if (slow > 20 && scale > 0.4) {
        scale *= 0.75;
        slow = 0;
      }
    };
    const start = () => {
      if (still.matches) {
        step(performance.now(), 1);
        return;
      }
      if (!raf && visible && !document.hidden) {
        last = performance.now();
        raf = requestAnimationFrame(loop);
      }
    };
    redrawRef.current = start;

    const observer = new IntersectionObserver(([entry]) => {
      visible = entry.isIntersecting;
      if (visible) start();
    });
    observer.observe(canvas);
    const resize = new ResizeObserver(() => {
      if (still.matches) step(performance.now(), 1);
    });
    resize.observe(canvas);
    document.addEventListener("visibilitychange", start);
    still.addEventListener("change", start);
    start();

    return () => {
      disposed = true;
      cancelAnimationFrame(raf);
      observer.disconnect();
      resize.disconnect();
      document.removeEventListener("visibilitychange", start);
      still.removeEventListener("change", start);
      canvas.removeEventListener("webglcontextlost", lost);
      painter.dispose();
    };
  }, [fps, flat]);

  // With reduced motion nothing runs between states: draw the new one once.
  useEffect(() => {
    redrawRef.current();
  }, [mood, lens]);

  return <canvas key={flat ? "2d" : "gl"} ref={canvasRef} aria-hidden="true" className={cn("block h-full w-full", className)} />;
}
