import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api, type DataMeta, type GamesPage, type PlatformOption } from "../api";
import { Cover, PlatformChips, formatDate } from "../components";

const SORTS = [
  { value: "metascore:desc", label: "Metascore: сначала высокий" },
  { value: "metascore:asc", label: "Metascore: сначала низкий" },
  { value: "userscore:desc", label: "Оценка игроков: сначала высокая" },
  { value: "userscore:asc", label: "Оценка игроков: сначала низкая" },
  { value: "release_date:desc", label: "Сначала новые" },
  { value: "title:asc", label: "По названию" },
];

export function GamesList() {
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const platform = params.get("platform") ?? "";
  const sortValue = params.get("sort") ?? "metascore:desc";
  const page = Number(params.get("page") ?? 1);

  const [search, setSearch] = useState(q);
  const [platforms, setPlatforms] = useState<PlatformOption[]>([]);
  const [data, setData] = useState<GamesPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  // Обновляет параметры в URL: фильтры живут в адресе, работает «назад» и ссылки.
  const update = (patch: Record<string, string>) => {
    const next = new URLSearchParams(params);
    Object.entries(patch).forEach(([k, v]) => (v ? next.set(k, v) : next.delete(k)));
    if (!("page" in patch)) next.delete("page");
    setParams(next);
  };

  const [meta, setMeta] = useState<DataMeta | null>(null);

  useEffect(() => {
    api.platforms().then(setPlatforms).catch(() => setPlatforms([]));
    api.meta().then(setMeta); // только в статической сборке: когда обновлены данные
  }, []);

  // Поиск с задержкой, чтобы не дёргать API на каждую букву.
  useEffect(() => {
    const t = setTimeout(() => search !== q && update({ q: search.trim() }), 300);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search]);

  useEffect(() => {
    const [sort, order] = sortValue.split(":");
    setLoading(true);
    setError(null);
    api
      .games({ q, platform, sort, order, page })
      .then(setData)
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, [q, platform, sortValue, page]);

  const pages = data ? Math.max(1, Math.ceil(data.total / data.per_page)) : 1;

  return (
    <>
      <section className="filters">
        <input
          className="input filters__search"
          type="search"
          placeholder="Поиск по названию…"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select className="input" value={platform} onChange={(e) => update({ platform: e.target.value })}>
          <option value="">Все платформы</option>
          {platforms.map((p) => (
            <option key={p.slug} value={p.slug}>
              {p.name} ({p.games})
            </option>
          ))}
        </select>
        <select className="input" value={sortValue} onChange={(e) => update({ sort: e.target.value })}>
          {SORTS.map((s) => (
            <option key={s.value} value={s.value}>
              {s.label}
            </option>
          ))}
        </select>
      </section>

      {data && (
        <p className="muted">
          Найдено игр: {data.total}
          {meta && <> · данные обновлены {formatDate(meta.updated_at, true)} (МСК)</>}
        </p>
      )}
      {error && <p className="state state--error">{error}</p>}
      {loading && !data && <p className="state">Загрузка…</p>}
      {data && data.items.length === 0 && (
        <p className="state">Ничего не найдено. Если база пустая, дождитесь первого обхода.</p>
      )}

      <ul className={`grid ${loading ? "grid--loading" : ""}`}>
        {data?.items.map((g) => (
          <li key={g.slug}>
            <Link to={`/games/${g.slug}`} className="card">
              <Cover src={g.cover_url} alt={g.title} />
              <div className="card__body">
                <h3 className="card__title">{g.title}</h3>
                <p className="muted small">
                  {g.developer ?? "Разработчик неизвестен"} · {formatDate(g.release_date)}
                </p>
                {g.genres.length > 0 && <p className="small">{g.genres.join(", ")}</p>}
                <PlatformChips platforms={g.platforms} />
              </div>
            </Link>
          </li>
        ))}
      </ul>

      {pages > 1 && (
        <nav className="pager">
          <button className="btn" disabled={page <= 1} onClick={() => update({ page: String(page - 1) })}>
            ← Назад
          </button>
          <span>
            {page} из {pages}
          </span>
          <button className="btn" disabled={page >= pages} onClick={() => update({ page: String(page + 1) })}>
            Вперёд →
          </button>
        </nav>
      )}
    </>
  );
}
