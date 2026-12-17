// Interface sounds, synthesized with WebAudio: no audio files, nothing to
// download. They are quiet on purpose and silent when the assistant is muted.

export type Cue = "wake" | "listen" | "sent" | "done" | "error" | "confirm" | "open" | "close";

interface Note {
  /** Hz at the start of the note */
  from: number;
  /** Hz at the end (a glide), defaults to `from` */
  to?: number;
  /** seconds after the cue starts */
  at: number;
  /** seconds */
  length: number;
  gain: number;
  wave?: OscillatorType;
}

// Each cue is a few sine notes with a soft attack and a long tail. Rising
// intervals mean "over to you", falling ones mean "finished".
const CUES: Record<Cue, Note[]> = {
  wake: [
    { from: 659.25, at: 0, length: 0.22, gain: 0.07 },
    { from: 987.77, at: 0.09, length: 0.34, gain: 0.07 },
    { from: 1975.53, at: 0.09, length: 0.3, gain: 0.015 },
  ],
  listen: [{ from: 880, to: 932, at: 0, length: 0.16, gain: 0.05 }],
  sent: [{ from: 740, to: 587.33, at: 0, length: 0.14, gain: 0.045 }],
  done: [
    { from: 783.99, at: 0, length: 0.18, gain: 0.05 },
    { from: 1174.66, at: 0.1, length: 0.4, gain: 0.05 },
  ],
  error: [
    { from: 233.08, at: 0, length: 0.2, gain: 0.07, wave: "triangle" },
    { from: 207.65, at: 0.14, length: 0.3, gain: 0.07, wave: "triangle" },
  ],
  confirm: [
    { from: 698.46, at: 0, length: 0.14, gain: 0.055 },
    { from: 698.46, at: 0.18, length: 0.24, gain: 0.055 },
  ],
  open: [{ from: 520, to: 780, at: 0, length: 0.12, gain: 0.03 }],
  close: [{ from: 700, to: 480, at: 0, length: 0.1, gain: 0.025 }],
};

let context: AudioContext | null = null;
let muted = false;

/** Silence every cue (the user turned sounds or voice replies off). */
export function setSoundsMuted(value: boolean): void {
  muted = value;
}

export function playCue(cue: Cue): void {
  if (muted || typeof window === "undefined") return;
  try {
    const Ctor = window.AudioContext;
    if (!Ctor) return;
    context ??= new Ctor();
    // Before the first click on the page the browser keeps audio suspended:
    // a cue that cannot be heard is dropped instead of queued for later.
    if (context.state === "suspended") {
      void context.resume().catch(() => undefined);
      if (context.state === "suspended") return;
    }
    const start = context.currentTime + 0.01;
    for (const note of CUES[cue]) {
      const oscillator = context.createOscillator();
      const gain = context.createGain();
      const t0 = start + note.at;
      oscillator.type = note.wave ?? "sine";
      oscillator.frequency.setValueAtTime(note.from, t0);
      if (note.to) oscillator.frequency.exponentialRampToValueAtTime(note.to, t0 + note.length);
      gain.gain.setValueAtTime(0.0001, t0);
      gain.gain.exponentialRampToValueAtTime(note.gain, t0 + 0.012);
      gain.gain.exponentialRampToValueAtTime(0.0001, t0 + note.length);
      oscillator.connect(gain).connect(context.destination);
      oscillator.start(t0);
      oscillator.stop(t0 + note.length + 0.02);
    }
  } catch {
    // No audio output here: the interface works without sound.
  }
}
