export type PlayerLayout = "full" | "standard" | "minimal";
export const PLAYER_LAYOUT_KEY = "groove.playerLayout";
export function playerLayout(value: unknown): PlayerLayout {
  return value === "standard" || value === "minimal" ? value : "full";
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
