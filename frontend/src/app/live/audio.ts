// Microphone capture and speech playback for the assistant.
// Both sides of the Live protocol use 16-bit signed little-endian mono PCM.

export const MIC_RATE = 16000;
const FRAME_SAMPLES = MIC_RATE / 10; // one frame is about 100 ms

// Runs on the audio thread: averages the device's samples down to 16 kHz and
// posts Int16 frames. "flush" posts what is left, then null.
const CAPTURE_WORKLET = `
class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / ${MIC_RATE};
    this.pos = 0; this.sum = 0; this.count = 0;
    this.frame = new Int16Array(${FRAME_SAMPLES}); this.filled = 0;
    this.port.onmessage = () => { this.post(); this.port.postMessage(null); };
  }
  post() {
    if (this.filled) this.port.postMessage(this.frame.slice(0, this.filled).buffer);
    this.filled = 0;
  }
  process(inputs) {
    const input = inputs[0] && inputs[0][0];
    if (!input) return true;
    for (let i = 0; i < input.length; i++) {
      this.sum += input[i]; this.count++; this.pos++;
      while (this.pos >= this.step) {
        this.pos -= this.step;
        const s = Math.max(-1, Math.min(1, this.sum / this.count));
        this.frame[this.filled++] = s < 0 ? s * 32768 : s * 32767;
        if (this.filled === this.frame.length) this.post();
        if (this.pos < this.step) { this.sum = 0; this.count = 0; }
      }
    }
    return true;
  }
}
registerProcessor("pcm-capture", PcmCapture);
`;

/**
 * Start recording the microphone. `onFrame` gets 16 kHz mono PCM16, about
 * every 100 ms. Returns a function that stops the recording; it resolves
 * after the last frame has been delivered.
 */
export async function startMic(onFrame: (pcm: ArrayBuffer) => void): Promise<() => Promise<void>> {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error("This browser cannot record audio here (the page needs https or localhost).");
  }
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  const context = new AudioContext();
  const moduleUrl = URL.createObjectURL(new Blob([CAPTURE_WORKLET], { type: "application/javascript" }));
  let finished: (() => void) | null = null;
  const release = async () => {
    stream.getTracks().forEach((track) => track.stop());
    await context.close().catch(() => undefined);
  };
  try {
    await context.audioWorklet.addModule(moduleUrl);
    await context.resume();
    const node = new AudioWorkletNode(context, "pcm-capture", { numberOfOutputs: 0, channelCount: 1 });
    node.port.onmessage = (event: MessageEvent<ArrayBuffer | null>) => {
      if (event.data) onFrame(event.data);
      else finished?.();
    };
    context.createMediaStreamSource(stream).connect(node);
    return async () => {
      await new Promise<void>((resolve) => {
        finished = resolve;
        node.port.postMessage("flush");
        setTimeout(resolve, 300); // the audio thread did not answer: stop anyway
      });
      await release();
    };
  } catch (error) {
    await release();
    throw error;
  } finally {
    URL.revokeObjectURL(moduleUrl);
  }
}

/** How loud a PCM16 frame is, 0 to 1 (root mean square). */
export function frameLevel(pcm: ArrayBuffer): number {
  const samples = new Int16Array(pcm, 0, Math.floor(pcm.byteLength / 2));
  if (!samples.length) return 0;
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    const s = samples[i] / 32768;
    sum += s * s;
  }
  return Math.sqrt(sum / samples.length);
}

/** Plays PCM16 mono frames one after another as they arrive. */
export class PcmPlayer {
  private context: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private scope: Uint8Array | null = null;
  private nextStart = 0;
  private playing = new Set<AudioBufferSourceNode>();

  /** True while speech is coming out of the speakers. */
  get active(): boolean {
    return this.playing.size > 0;
  }

  /** How loud the speech is right now, 0 to 1. Cheap: meant to be read every frame. */
  level(): number {
    if (!this.analyser || !this.scope || !this.playing.size) return 0;
    this.analyser.getByteTimeDomainData(this.scope);
    let sum = 0;
    for (let i = 0; i < this.scope.length; i++) {
      const s = (this.scope[i] - 128) / 128;
      sum += s * s;
    }
    return Math.sqrt(sum / this.scope.length);
  }

  play(pcm: ArrayBuffer, rate: number): void {
    const samples = new Int16Array(pcm, 0, Math.floor(pcm.byteLength / 2));
    if (!samples.length) return;
    try {
      const context = (this.context ??= new AudioContext());
      if (!this.analyser) {
        this.analyser = context.createAnalyser();
        this.analyser.fftSize = 256;
        this.scope = new Uint8Array(this.analyser.fftSize);
        this.analyser.connect(context.destination);
      }
      void context.resume();
      const buffer = context.createBuffer(1, samples.length, rate);
      const channel = buffer.getChannelData(0);
      for (let i = 0; i < samples.length; i++) channel[i] = samples[i] / 32768;
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(this.analyser);
      this.nextStart = Math.max(this.nextStart, context.currentTime + 0.03);
      source.start(this.nextStart);
      this.nextStart += buffer.duration;
      this.playing.add(source);
      source.onended = () => this.playing.delete(source);
    } catch {
      // No audio output (or a sample rate the browser refuses): the text is still shown.
    }
  }

  stop(): void {
    this.playing.forEach((source) => {
      try {
        source.stop();
      } catch {
        // already ended
      }
    });
    this.playing.clear();
    this.nextStart = 0;
  }

  close(): void {
    this.stop();
    void this.context?.close().catch(() => undefined);
    this.context = null;
    this.analyser = null;
    this.scope = null;
  }
}
