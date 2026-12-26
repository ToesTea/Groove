// A snapshot is the latest window of measured, quantized microphone levels.
// Play its new samples from a bounded buffer at their original 16 Hz cadence.
export const WAVE_SIZE = 150;
export const WAVE_STEP = 4;
export const SAMPLE_MS = 62.5;
type Level = number | null;

export function samples(wave: number[] = []): number[] {
  return wave
    .slice(-WAVE_SIZE)
    .filter((n) => Number.isInteger(n) && n >= 0 && n <= 31);
}
export function overlap(previous: number[], next: number[]): number {
  for (let n = Math.min(previous.length, next.length); n > 0; n--) {
    if (
      next.slice(0, n).every((v, i) => v === previous[previous.length - n + i])
    ) {
      return n;
    }
  }
  return 0;
}
export function wavePath(
  values: Level[],
  start = WAVE_SIZE - values.length,
): string {
  return values
    .map((v, i) => {
      if (v === null) return "";
      const h = (v * 29) / 31;
      return `M${2 + (start + i) * WAVE_STEP} ${30 - h}v${2 * h}`;
    })
    .filter(Boolean)
    .join(" ");
}

export class WaveBuffer {
  history: Level[] = [];
  pending: number[] = [];
  private recent: number[] = [];
  private lastTime?: number;
  private fraction = 0;
  private path = "";
  private dirty = true;

  private reserve: number;
  constructor(reserve: number) {
    this.reserve = reserve;
  }

  ingest(next: number[]) {
    if (!next.length) {
      this.history = [];
      this.pending = [];
      this.recent = [];
      this.lastTime = undefined;
      this.fraction = 0;
    } else if (!this.recent.length) {
      // Leave measured samples ahead of the playhead to absorb polling jitter.
      const split = Math.max(1, next.length - this.reserve);
      this.history = next.slice(0, split);
      this.pending = next.slice(split);
    } else {
      const shared = overlap(this.recent, next);
      if (shared === next.length) return; // identical/contained snapshot
      // If the windows do not overlap, retain only the fresh window in the
      // queue. Already displayed bars keep their positions and scroll away.
      this.pending = (
        shared ? [...this.pending, ...next.slice(shared)] : next
      ).slice(-WAVE_SIZE);
    }
    this.recent = next;
    this.dirty = true;
  }

  frame(now: number) {
    if (!this.recent.length) return { path: "", offset: 0 };
    const elapsed = Math.max(0, now - (this.lastTime ?? now));
    this.lastTime = now;
    this.fraction += elapsed / SAMPLE_MS;
    const steps = Math.floor(this.fraction);
    this.fraction -= steps;
    if (steps) {
      const added = this.pending.splice(0, steps);
      // No new audio levels: leave an actual gap, never replay old samples.
      const missing = Math.min(WAVE_SIZE, steps - added.length);
      this.history = [
        ...this.history,
        ...added,
        ...Array<Level>(missing).fill(null),
      ].slice(-WAVE_SIZE);
      this.dirty = true;
    }
    if (this.dirty) {
      // One measured bar beyond the right edge enters as the SVG translates.
      this.path = wavePath(
        [...this.history, this.pending[0] ?? null],
        WAVE_SIZE - this.history.length,
      );
      this.dirty = false;
    }
    return { path: this.path, offset: this.fraction * WAVE_STEP };
  }
}
