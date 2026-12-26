// A snapshot is the latest window of measured, quantized microphone levels.
// Play its new samples from a bounded buffer at their original 16 Hz cadence.
export const WAVE_SIZE = 150;
export const WAVE_WINDOW = 320;
export const WAVE_STEP = 4;
export const SAMPLE_MS = 62.5;
type Level = number | null;

export function samples(wave: number[] = []): number[] {
  return wave
    .slice(-WAVE_WINDOW)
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
      const h = Math.max(0.5, (v * 29) / 31);
      return `M${2 + (start + i) * WAVE_STEP} ${30 - h}v${2 * h}`;
    })
    .filter(Boolean)
    .join(" ");
}

export class WaveBuffer {
  history: Level[] = [];
  pending: number[] = [];
  private recent: number[] = [];
  private lastEnd?: number;
  private lastTime?: number;
  private fraction = 0;
  private path = "";
  private dirty = true;

  private reserve: number;
  constructor(reserve: number) {
    this.reserve = reserve;
  }

  ingest(next: number[], end?: number) {
    if (!next.length) {
      this.history = [];
      this.pending = [];
      this.recent = [];
      this.lastTime = undefined;
      this.fraction = 0;
      this.lastEnd = undefined;
    } else if (!this.recent.length) {
      // Leave measured samples ahead of the playhead to absorb polling jitter.
      const split = Math.max(1, next.length - this.reserve);
      this.history = next.slice(0, split).slice(-WAVE_SIZE);
      this.pending = next.slice(split);
    } else {
      const delta =
        end !== undefined && this.lastEnd !== undefined
          ? end - this.lastEnd
          : undefined;
      const shared =
        delta === undefined
          ? overlap(this.recent, next)
          : delta === 0
            ? next.length
            : delta > 0
              ? Math.max(0, next.length - delta)
              : 0;
      if (shared === next.length) return; // identical/contained snapshot
      // If the windows do not overlap, retain only the fresh window in the
      // queue. Already displayed bars keep their positions and scroll away.
      this.pending = (
        shared ? [...this.pending, ...next.slice(shared)] : next
      ).slice(-Math.max(WAVE_SIZE, this.reserve + 96));
    }
    this.recent = next;
    this.lastEnd = end;
    this.dirty = true;
  }

  frame(now: number) {
    if (!this.recent.length) return { path: "", offset: 0 };
    const elapsed = Math.max(0, now - (this.lastTime ?? now));
    this.lastTime = now;
    this.fraction = Math.min(
      this.pending.length,
      this.fraction + elapsed / SAMPLE_MS,
    );
    const steps = Math.floor(this.fraction);
    this.fraction -= steps;
    if (steps) {
      const added = this.pending.splice(0, steps);
      // On delayed delivery, hold the last measured window instead of
      // scrolling empty space or inventing/replaying audio levels.
      this.history = [...this.history, ...added].slice(-WAVE_SIZE);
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
