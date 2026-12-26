// A snapshot is the latest window of quantized microphone levels, not a
// stream of new samples. Only append the non-overlapping measured suffix.
export const WAVE_SIZE = 150;
export const WAVE_STEP = 4;
export function samples(wave: number[] = []): number[] {
  return wave
    .slice(-WAVE_SIZE)
    .filter((n) => Number.isInteger(n) && n >= 0 && n <= 31);
}
export function overlap(previous: number[], next: number[]): number {
  for (let n = Math.min(previous.length, next.length); n > 0; n--) {
    if (
      next.slice(0, n).every((v, i) => v === previous[previous.length - n + i])
    )
      return n;
  }
  return 0;
}
export function wavePath(
  values: number[],
  start = WAVE_SIZE - values.length,
): string {
  return values
    .map((v, i) => {
      const h = (v * 29) / 31;
      return `M${2 + (start + i) * WAVE_STEP} ${30 - h}v${2 * h}`;
    })
    .join(" ");
}
export function transition(previous: number[], next: number[]) {
  const shared = overlap(previous, next);
  const added = next.slice(shared);
  // Without overlap, continuity cannot be established. Display the received
  // window directly instead of inventing or replaying missing samples.
  const slide =
    shared > 0 &&
    added.length > 0 &&
    next.length === Math.min(WAVE_SIZE, previous.length + added.length);
  const distance = slide ? added.length * WAVE_STEP : 0;
  return {
    path: wavePath(next),
    scrollingPath:
      slide && distance
        ? wavePath([...previous, ...added], WAVE_SIZE - previous.length)
        : wavePath(next),
    distance,
  };
}
