import type { Platform } from "./api";

/** Цвет оценки по шкале Metacritic: зелёный ≥ 75, жёлтый 50–74, красный < 50. */
function tone(value: number | null, max: number): string {
  if (value === null) return "none";
  const pct = (value / max) * 100;
  return pct >= 75 ? "good" : pct >= 50 ? "mid" : "bad";
}

export function Score({ value, kind }: { value: number | null; kind: "meta" | "user" }) {
  const max = kind === "meta" ? 100 : 10;
  const text = value === null ? "—" : kind === "user" ? value.toFixed(1) : String(value);
  return (
    <span
      className={`score score--${kind} score--${tone(value, max)}`}
      title={kind === "meta" ? "Metascore (критики)" : "Userscore (игроки)"}
    >
      {text}
    </span>
  );
}

export function PlatformChips({ platforms }: { platforms: Platform[] }) {
  return (
    <ul className="chips">
      {platforms.map((p) => (
        <li key={p.slug} className="chip">
          <span className="chip__name">{p.name}</span>
          <Score value={p.metascore} kind="meta" />
          <Score value={p.userscore} kind="user" />
        </li>
      ))}
    </ul>
  );
}

export function Cover({ src, alt, className }: { src: string | null; alt: string; className?: string }) {
  return src ? (
    <img className={`cover ${className ?? ""}`} src={src} alt={alt} loading="lazy" />
  ) : (
    <div className={`cover cover--empty ${className ?? ""}`}>нет обложки</div>
  );
}

export function formatDate(value: string | null, withTime = false): string {
  if (!value) return "—";
  const d = new Date(value);
  return withTime
    ? d.toLocaleString("ru-RU", { dateStyle: "medium", timeStyle: "short", timeZone: "Europe/Moscow" })
    : d.toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" });
}
