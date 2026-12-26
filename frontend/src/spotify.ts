// Use a direct entity link only for a verified Spotify ID; otherwise search.
export type SpotifyCategory = "tracks" | "albums" | "artists";
export const spotifyId = (id: unknown): id is string =>
  typeof id === "string" && id.length === 22 && /^[A-Za-z0-9]{22}$/.test(id);
export function spotifySearch(
  category: SpotifyCategory,
  name: string | null | undefined,
  artist?: string | null,
): string | undefined {
  const term = name?.trim();
  if (!term) return undefined;
  const query = [term, artist?.trim()].filter(Boolean).join(" ");
  return `https://open.spotify.com/search/${encodeURIComponent(query)}/${category}`;
}
export function spotifyHref(
  category: SpotifyCategory,
  id: unknown,
  name: string | null | undefined,
  artist?: string | null,
): string | undefined {
  if (!name?.trim()) return undefined;
  return spotifyId(id)
    ? `https://open.spotify.com/${category.slice(0, -1)}/${id}`
    : spotifySearch(category, name, artist);
}
