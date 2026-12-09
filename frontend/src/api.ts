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

export interface LetsplayVideo {
  id: string;
  url: string;
  embed_url: string;
  title: string;
  channel: string;
  views: number;
  duration_sec: number;
  published_at: string | null;
}

export interface Letsplay {
  status: "ok" | "not_found" | "no_transcript" | "transcript_blocked" | "transcript_error" | "llm_error" | "search_error";
  video: LetsplayVideo | null;
  summary: { summary: string; likes: string[]; dislikes: string[]; verdict: "positive" | "mixed" | "negative" | "unclear" } | null;
  transcript?: { language: string | null; is_generated: boolean | null; minutes: number; chunks?: number } | null;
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
  letsplay?: Letsplay | null;
  letsplay_checked_at?: string | null;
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

export interface DataMeta {
  updated_at: string;
  total: number;
}

// ------------------------------------------------------------------ мониторинг

export type Counters = Record<string, number>;

export interface MonitorStage {
  key: string;
  label: string;
  status: "pending" | "running" | "done" | "skipped" | "error";
  total: number;
  done: number;
  failed: number;
  current: string | null;
  detail: string | null;
}

export interface MonitorEvent {
  at: string;
  level: "info" | "warning" | "error";
  text: string;
}

export interface LiveRun {
  trigger: string;
  status: "running" | "ok" | "partial" | "error";
  started_at: string;
  finished_at: string | null;
  error: string | null;
  stages: MonitorStage[];
  counters: Counters;
  sources: Record<string, Counters>;
}

export interface RunStats {
  stages?: Record<string, { total: number; done: number; failed: number; status: string }>;
  counters?: Counters;
  sources?: Record<string, Counters>;
  failed_items?: Record<string, string>;
}

export interface CrawlRun {
  id: number;
  started_at: string;
  finished_at: string | null;
  duration_sec: number | null;
  trigger: string;
  status: "ok" | "partial" | "error";
  error: string | null;
  stats: RunStats;
}

export interface Coverage {
  games: number;
  crawled_today: number;
  critic_summary: number;
  user_summary: number;
  similar: number;
  letsplay_checked: number;
  letsplay_summary: number;
  letsplay_statuses: Record<string, number>;
}

export interface MonitorData {
  live: { running: boolean; run: LiveRun | null; events: MonitorEvent[] } | null; // null в статической версии
  schedule: { enabled: boolean; interval_minutes: number; next_run_at: string | null } | null;
  coverage: Coverage;
  youtube_quota: { searches: number; limit: number };
  runs: CrawlRun[];
}

/** Ручной запуск обхода. Если на сервере задан ADMIN_TOKEN, его нужно передать. */
export async function runCrawl(token?: string): Promise<"started" | "running" | "forbidden"> {
  const res = await fetch("/api/crawl/run", { method: "POST", headers: token ? { "X-Admin-Token": token } : {} });
  if (res.status === 409) return "running";
  if (res.status === 403) return "forbidden";
  if (!res.ok) throw new Error(`Ошибка сервера (${res.status})`);
  return "started";
}

/** Статическая сборка (GitHub Pages): данные берутся из JSON-файлов, а не из API. */
export const STATIC = import.meta.env.VITE_STATIC === "true";
const DATA_URL = `${import.meta.env.BASE_URL}data`;
const PER_PAGE = 24;

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path);
  if (!res.ok) throw new Error(res.status === 404 ? "Не найдено" : `Ошибка сервера (${res.status})`);
  return res.json();
}

// ------------------------------------------------------------------ режим с бэкендом

const backendApi = {
  games(query: GamesQuery) {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([k, v]) => v !== undefined && v !== "" && params.set(k, String(v)));
    return get<GamesPage>(`/api/games?${params}`);
  },
  game: (slug: string) => get<Game>(`/api/games/${encodeURIComponent(slug)}`),
  platforms: () => get<PlatformOption[]>("/api/platforms"),
  meta: async (): Promise<DataMeta | null> => null,
  monitor: () => get<MonitorData>("/api/monitor"),
};

// ------------------------------------------------------------------ статический режим
// Фильтр, поиск и сортировка повторяют логику бэкенда (app/services/catalog.py).

let allGames: Promise<GameShort[]> | null = null;
const loadAll = () => (allGames ??= get<GameShort[]>(`${DATA_URL}/games.json`));

function bestScore(g: GameShort, key: "metascore" | "userscore", platform?: string): number | null {
  const values = g.platforms
    .filter((p) => !platform || p.slug === platform)
    .map((p) => p[key])
    .filter((v): v is number => v !== null);
  return values.length ? Math.max(...values) : null;
}

function compare(a: string | number | null, b: string | number | null, desc: boolean): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1; // пустые значения всегда в конце
  if (b === null) return -1;
  const r = typeof a === "string" ? a.localeCompare(String(b), "ru") : a - (b as number);
  return desc ? -r : r;
}

const staticApi = {
  async games({ q, platform, sort = "metascore", order = "desc", page = 1 }: GamesQuery): Promise<GamesPage> {
    const needle = q?.trim().toLowerCase();
    const key = (g: GameShort): string | number | null =>
      sort === "userscore" || sort === "metascore"
        ? bestScore(g, sort, platform)
        : sort === "release_date"
          ? g.release_date
          : g.title.toLowerCase();

    const items = (await loadAll())
      .filter((g) => !platform || g.platforms.some((p) => p.slug === platform))
      .filter((g) => !needle || g.title.toLowerCase().includes(needle))
      .sort((a, b) => compare(key(a), key(b), order === "desc"));
    return { items: items.slice((page - 1) * PER_PAGE, page * PER_PAGE), total: items.length, page, per_page: PER_PAGE };
  },
  game: (slug: string) => get<Game>(`${DATA_URL}/games/${encodeURIComponent(slug)}.json`),
  async platforms(): Promise<PlatformOption[]> {
    const counts = new Map<string, PlatformOption>();
    for (const g of await loadAll())
      for (const p of g.platforms) {
        const item = counts.get(p.slug) ?? { slug: p.slug, name: p.name, games: 0 };
        item.games += 1;
        counts.set(p.slug, item);
      }
    return [...counts.values()].sort((a, b) => b.games - a.games);
  },
  meta: () => get<DataMeta>(`${DATA_URL}/meta.json`).catch(() => null),
  monitor: () => get<MonitorData>(`${DATA_URL}/monitor.json`),
};

export const api = STATIC ? staticApi : backendApi;
