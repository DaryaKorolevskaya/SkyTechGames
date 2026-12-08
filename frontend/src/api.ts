export interface Platform {
  slug: string;
  name: string;
  metascore: number | null;
  userscore: number | null;
}

export interface GameShort {
  slug: string;
  title: string;
  cover_url: string | null;
  developer: string | null;
  release_date: string | null;
  genres: string[];
  platforms: Platform[];
}

export interface ReviewSummary {
  likes: string[];
  dislikes: string[];
  summary: string;
}

export interface SimilarGame {
  slug: string;
  title: string;
  cover_url: string | null;
  score: number;
}

export interface Game extends GameShort {
  description: string | null;
  video_url: string | null;
  tags: string[];
  critic_summary: ReviewSummary | null;
  user_summary: ReviewSummary | null;
  summaries_updated_at: string | null;
  last_crawled_at: string | null;
  similar: SimilarGame[];
}

export interface GamesPage {
  items: GameShort[];
  total: number;
  page: number;
  per_page: number;
}

export interface PlatformOption {
  slug: string;
  name: string;
  games: number;
}

export interface GamesQuery {
  q?: string;
  platform?: string;
  sort?: string;
  order?: string;
  page?: number;
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(res.status === 404 ? "Не найдено" : `Ошибка сервера (${res.status})`);
  return res.json();
}

export const api = {
  games(query: GamesQuery) {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([k, v]) => v !== undefined && v !== "" && params.set(k, String(v)));
    return get<GamesPage>(`/api/games?${params}`);
  },
  game: (slug: string) => get<Game>(`/api/games/${encodeURIComponent(slug)}`),
  platforms: () => get<PlatformOption[]>("/api/platforms"),
};
