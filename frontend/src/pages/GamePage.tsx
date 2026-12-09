import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api, type Game, type ReviewSummary } from "../api";
import { Cover, Score, formatDate } from "../components";

function SummaryBlock({ title, summary }: { title: string; summary: ReviewSummary | null }) {
  return (
    <section className="panel">
      <h3>{title}</h3>
      {!summary ? (
        <p className="muted">Резюме пока нет: отзывов мало или они ещё не обработаны.</p>
      ) : (
        <>
          {summary.summary && <p>{summary.summary}</p>}
          <h4 className="likes">Нравится</h4>
          {summary.likes.length ? (
            <ul className="list">{summary.likes.map((x, i) => <li key={i}>{x}</li>)}</ul>
          ) : (
            <p className="muted small">—</p>
          )}
          <h4 className="dislikes">Не нравится</h4>
          {summary.dislikes.length ? (
            <ul className="list">{summary.dislikes.map((x, i) => <li key={i}>{x}</li>)}</ul>
          ) : (
            <p className="muted small">Серьёзных претензий нет</p>
          )}
        </>
      )}
    </section>
  );
}

const VERDICT: Record<string, { text: string; tone: string }> = {
  positive: { text: "Блогеру понравилось", tone: "good" },
  mixed: { text: "Смешанные впечатления", tone: "mid" },
  negative: { text: "Блогеру не понравилось", tone: "bad" },
  unclear: { text: "Мнение не ясно", tone: "none" },
};

function LetsplayBlock({ letsplay }: { letsplay: Game["letsplay"] }) {
  if (!letsplay || !letsplay.video) return null; // ролик не искали или не нашли — блок не показываем
  const { video, summary } = letsplay;
  const verdict = summary ? VERDICT[summary.verdict] ?? VERDICT.unclear : null;
  return (
    <section className="panel">
      <h3>Летсплей</h3>
      <p className="muted small">
        <a href={video.url} target="_blank" rel="noreferrer" className="link">
          {video.title}
        </a>{" "}
        · {video.channel} · {video.views.toLocaleString("ru-RU")} просмотров
      </p>
      <div className="video">
        <iframe src={video.embed_url} title={video.title} allowFullScreen allow="fullscreen; picture-in-picture" />
      </div>
      {summary && (
        <div className="letsplay__summary">
          {verdict && <span className={`badge badge--${verdict.tone}`}>{verdict.text}</span>}
          {summary.summary && <p>{summary.summary}</p>}
          <div className="summaries">
            <div>
              <h4 className="likes">Хвалит</h4>
              {summary.likes.length ? (
                <ul className="list">{summary.likes.map((x, i) => <li key={i}>{x}</li>)}</ul>
              ) : (
                <p className="muted small">—</p>
              )}
            </div>
            <div>
              <h4 className="dislikes">Ругает</h4>
              {summary.dislikes.length ? (
                <ul className="list">{summary.dislikes.map((x, i) => <li key={i}>{x}</li>)}</ul>
              ) : (
                <p className="muted small">Серьёзных претензий нет</p>
              )}
            </div>
          </div>
          {letsplay.transcript && (
            <p className="muted small">
              Заключение составлено по расшифровке первых {letsplay.transcript.minutes} мин ролика
              {letsplay.transcript.is_generated ? " (автоматические субтитры)" : ""}.
            </p>
          )}
        </div>
      )}
    </section>
  );
}

export function GamePage() {
  const { slug = "" } = useParams();
  const [game, setGame] = useState<Game | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setGame(null);
    setError(null);
    window.scrollTo(0, 0);
    api.game(slug).then(setGame).catch((e: Error) => setError(e.message));
  }, [slug]);

  if (error) return <p className="state state--error">{error}</p>;
  if (!game) return <p className="state">Загрузка…</p>;

  return (
    <article className="game">
      <Link to="/" className="back">← К списку игр</Link>

      <div className="game__hero">
        <Cover src={game.cover_url} alt={game.title} className="cover--large" />
        <div>
          <h1>{game.title}</h1>
          <dl className="meta">
            <dt>Разработчик</dt>
            <dd>{game.developer ?? "—"}</dd>
            <dt>Дата выхода</dt>
            <dd>{formatDate(game.release_date)}</dd>
            {game.genres.length > 0 && (
              <>
                <dt>Жанр</dt>
                <dd>{game.genres.join(", ")}</dd>
              </>
            )}
          </dl>
          {game.tags.length > 0 && (
            <ul className="tags">{game.tags.map((t) => <li key={t}>{t}</li>)}</ul>
          )}

          <table className="scores">
            <thead>
              <tr>
                <th>Платформа</th>
                <th>Metascore</th>
                <th>Оценка игроков</th>
              </tr>
            </thead>
            <tbody>
              {game.platforms.map((p) => (
                <tr key={p.slug}>
                  <td>{p.name}</td>
                  <td><Score value={p.metascore} kind="meta" /></td>
                  <td><Score value={p.userscore} kind="user" /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {game.description && (
        <section className="panel">
          <h3>Описание</h3>
          <p className="description">{game.description}</p>
        </section>
      )}

      {game.video_url && (
        <section className="panel">
          <h3>Трейлер</h3>
          <div className="video">
            <iframe src={game.video_url} title={`Трейлер ${game.title}`} allowFullScreen allow="autoplay; fullscreen" />
          </div>
        </section>
      )}

      <div className="summaries">
        <SummaryBlock title="Что говорят критики" summary={game.critic_summary} />
        <SummaryBlock title="Что говорят игроки" summary={game.user_summary} />
      </div>
      {game.summaries_updated_at && (
        <p className="muted small">Резюме обновлено {formatDate(game.summaries_updated_at, true)} (МСК)</p>
      )}

      <LetsplayBlock letsplay={game.letsplay} />

      <section className="panel">
        <h3>Похожие игры</h3>
        {game.similar.length === 0 ? (
          <p className="muted">Пока не нашлось: похожие появятся, когда в базе станет больше игр.</p>
        ) : (
          <ul className="similar">
            {game.similar.map((s) => (
              <li key={s.slug}>
                <Link to={`/games/${s.slug}`}>
                  <Cover src={s.cover_url} alt={s.title} className="cover--small" />
                  <span>{s.title}</span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
    </article>
  );
}
