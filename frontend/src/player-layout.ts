export type PlayerLayout = "full" | "standard" | "minimal";
export const LEGACY_PLAYER_LAYOUT_KEY = "groove.playerLayout";
export const PLAYER_LAYOUT_KEY = "groove.playerLayout.v2";
export function playerLayout(value: unknown): PlayerLayout {
  return value === "full" || value === "minimal" ? value : "standard";
}
// V1 saved Full even when the visitor never made a selection. Migrate that
// indistinguishable value to Standard once; retain explicit Minimal and all V2 choices.
export function initialPlayerLayout(
  current: unknown,
  legacy: unknown,
): PlayerLayout {
  return current == null
    ? legacy === "minimal"
      ? "minimal"
      : "standard"
    : playerLayout(current);
}
export function layoutFields(layout: PlayerLayout) {
  return {
    artwork: layout !== "minimal",
    extra: layout !== "minimal",
    footer: layout === "full",
  };
}
export function infoFit(available: number, measured: number) {
  return measured > 0 ? Math.min(1, Math.max(0, available) / measured) : 1;
}
