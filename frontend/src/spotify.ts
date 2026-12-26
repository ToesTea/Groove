// The live snapshot supplies titles and artists, not verified Spotify IDs.
// Link to the corresponding Spotify search instead of guessing an entity URI.
export function spotifySearch(
  category: "tracks" | "albums" | "artists",
  name: string | null | undefined,
  artist?: string | null,
): string | undefined {
  const term = name?.trim();
  if (!term) return undefined;
  const query = [term, artist?.trim()].filter(Boolean).join(" ");
  return `https://open.spotify.com/search/${encodeURIComponent(query)}/${category}`;
}
