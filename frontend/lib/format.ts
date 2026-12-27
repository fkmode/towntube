import type { PrivacyStatus, PublicationStatus } from "./types";

export const STATUS_LABELS: Record<PublicationStatus, string> = {
  DRAFT: "Brouillon",
  QUEUED: "En file d'attente",
  UPLOADING: "Envoi en cours",
  PROCESSING: "Traitement YouTube",
  SCHEDULED: "Programmée",
  PUBLISHED: "Publiée",
  FAILED: "Échec",
  CANCELLED: "Annulée",
};

export const STATUS_SHORT: Record<PublicationStatus, string> = {
  DRAFT: "Brouillon",
  QUEUED: "En file",
  UPLOADING: "Envoi",
  PROCESSING: "Traitement",
  SCHEDULED: "Programmée",
  PUBLISHED: "Publiée",
  FAILED: "Échec",
  CANCELLED: "Annulée",
};

export const PRIVACY_LABELS: Record<PrivacyStatus, string> = {
  public: "Publique",
  unlisted: "Non répertoriée",
  private: "Privée",
};

export const THUMB_LABELS: Record<string, string> = {
  NONE: "Aucune miniature",
  PENDING: "Miniature en attente",
  SENT: "Miniature envoyée",
  FAILED: "Miniature en échec",
};

export const JOB_LABELS: Record<string, string> = {
  UPLOAD: "Envoi de la vidéo",
  PROCESS: "Traitement YouTube",
  THUMBNAIL: "Envoi de la miniature",
  STATUS_SYNC: "Vérification de la publication",
};

export function isActiveStatus(status: PublicationStatus): boolean {
  return status === "QUEUED" || status === "UPLOADING" || status === "PROCESSING";
}

export function hasActiveWork(items: { status: PublicationStatus; cancel_requested?: boolean }[]): boolean {
  return items.some((p) => isActiveStatus(p.status) || p.cancel_requested);
}

export function formatBytes(bytes: number | null | undefined): string {
  if (!bytes || bytes <= 0) return "—";
  const units = ["o", "Ko", "Mo", "Go"];
  let value = bytes;
  let i = 0;
  while (value >= 1024 && i < units.length - 1) {
    value /= 1024;
    i += 1;
  }
  return `${value.toLocaleString("fr-FR", { maximumFractionDigits: value >= 100 ? 0 : 1 })} ${units[i]}`;
}

function partsToMap(parts: Intl.DateTimeFormatPart[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const p of parts) out[p.type] = p.value;
  return out;
}

export function formatDateTime(iso: string | null | undefined, tz: string, withZone = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  try {
    const opts: Intl.DateTimeFormatOptions = {
      timeZone: tz,
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    };
    if (withZone) opts.timeZoneName = "short";
    return new Intl.DateTimeFormat("fr-FR", opts).format(d).replace(",", " à");
  } catch {
    return d.toLocaleString("fr-FR");
  }
}

export function formatDate(iso: string | null | undefined, tz: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("fr-FR", {
      timeZone: tz,
      day: "2-digit",
      month: "short",
      year: "numeric",
    }).format(d);
  } catch {
    return d.toLocaleDateString("fr-FR");
  }
}

export function formatTime(iso: string | null | undefined, tz: string): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("fr-FR", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(d);
  } catch {
    return d.toLocaleTimeString("fr-FR");
  }
}

export function tzAbbreviation(tz: string, at: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone: tz, timeZoneName: "short" }).formatToParts(at);
    const name = parts.find((p) => p.type === "timeZoneName")?.value || "";
    return name.replace("GMT", "UTC");
  } catch {
    return "";
  }
}

export function tzLabel(tz: string): string {
  const abbr = tzAbbreviation(tz);
  return abbr ? `${tz} (${abbr})` : tz;
}

export function timezoneOffsetMs(date: Date, tz: string): number {
  const parts = partsToMap(
    new Intl.DateTimeFormat("en-US", {
      timeZone: tz,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    }).formatToParts(date)
  );
  const asUtc = Date.UTC(
    Number(parts.year),
    Number(parts.month) - 1,
    Number(parts.day),
    Number(parts.hour) % 24,
    Number(parts.minute),
    Number(parts.second)
  );
  return asUtc - Math.floor(date.getTime() / 1000) * 1000;
}

/** Convert a wall-clock datetime-local value ("2026-12-31T20:00") in `tz` to a UTC ISO string. */
export function zonedLocalToUtcIso(local: string, tz: string): string {
  const [datePart, timePart = "00:00"] = local.split("T");
  const [y, m, d] = datePart.split("-").map(Number);
  const [hh, mm] = timePart.split(":").map(Number);
  const naive = Date.UTC(y, m - 1, d, hh, mm, 0, 0);
  let guess = naive - timezoneOffsetMs(new Date(naive), tz);
  // Second pass handles DST transitions.
  guess = naive - timezoneOffsetMs(new Date(guess), tz);
  return new Date(guess).toISOString();
}

/** Convert a UTC ISO string to a datetime-local value ("YYYY-MM-DDTHH:mm") in `tz`. */
export function utcIsoToZonedLocal(iso: string | null | undefined, tz: string): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = partsToMap(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      hourCycle: "h23",
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    }).formatToParts(d)
  );
  const hh = String(Number(parts.hour) % 24).padStart(2, "0");
  return `${parts.year}-${parts.month}-${parts.day}T${hh}:${parts.minute}`;
}

/** Local calendar date key (YYYY-MM-DD) of an instant in `tz`. */
export function dayKey(iso: string | Date, tz: string): string {
  const d = typeof iso === "string" ? new Date(iso) : iso;
  const parts = partsToMap(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).formatToParts(d)
  );
  return `${parts.year}-${parts.month}-${parts.day}`;
}

export function localTodayKey(tz: string): string {
  return dayKey(new Date(), tz);
}

/** Convert "YYYY-MM-DD" + "HH:mm" wall time in `tz` to UTC ISO. */
export function zonedDateAndTimeToUtcIso(dateKey: string, time: string, tz: string): string {
  return zonedLocalToUtcIso(`${dateKey}T${time}`, tz);
}

export function dateKeyToUtcDate(dateKey: string): Date {
  const [y, m, d] = dateKey.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d));
}

export function addDays(dateKey: string, days: number): string {
  const d = dateKeyToUtcDate(dateKey);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function startOfMonthKey(year: number, monthIndex: number): string {
  return `${year}-${String(monthIndex + 1).padStart(2, "0")}-01`;
}

export function monthLabel(year: number, monthIndex: number): string {
  return new Intl.DateTimeFormat("fr-FR", { month: "long", year: "numeric", timeZone: "UTC" }).format(
    new Date(Date.UTC(year, monthIndex, 1))
  );
}

export function shortDayLabel(dateKey: string): string {
  const d = dateKeyToUtcDate(dateKey);
  return new Intl.DateTimeFormat("fr-FR", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }).format(d);
}

export function weekdayShort(dateKey: string): string {
  const d = dateKeyToUtcDate(dateKey);
  return new Intl.DateTimeFormat("fr-FR", { weekday: "short", timeZone: "UTC" }).format(d).replace(".", "");
}

export function dayNumber(dateKey: string): number {
  return dateKeyToUtcDate(dateKey).getUTCDate();
}

/** Monday-based weekday index (0 = Monday). */
export function mondayIndex(dateKey: string): number {
  const jsDay = dateKeyToUtcDate(dateKey).getUTCDay();
  return (jsDay + 6) % 7;
}

export function displayDateFor(pub: {
  status: PublicationStatus;
  publish_at: string | null;
  published_at: string | null;
  created_at: string | null;
  next_attempt_at?: string | null;
}): { label: string; iso: string | null } {
  if (pub.status === "SCHEDULED" && pub.publish_at) return { label: "Publication prévue", iso: pub.publish_at };
  if (pub.status === "PUBLISHED" && pub.published_at) return { label: "Publiée le", iso: pub.published_at };
  if (pub.status === "FAILED" && pub.next_attempt_at) return { label: "Nouvel essai", iso: pub.next_attempt_at };
  if (pub.publish_at && (pub.status === "DRAFT" || pub.status === "QUEUED")) {
    return { label: "Date souhaitée", iso: pub.publish_at };
  }
  return { label: "Créée le", iso: pub.created_at };
}

export function truncate(text: string, max = 120): string {
  if (text.length <= max) return text;
  return text.slice(0, max - 1).trimEnd() + "…";
}

export function relativeTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso).getTime();
  if (Number.isNaN(d)) return "";
  const diff = Math.round((d - Date.now()) / 1000);
  const abs = Math.abs(diff);
  const rtf = new Intl.RelativeTimeFormat("fr-FR", { numeric: "auto" });
  if (abs < 60) return rtf.format(diff, "second");
  if (abs < 3600) return rtf.format(Math.round(diff / 60), "minute");
  if (abs < 86400) return rtf.format(Math.round(diff / 3600), "hour");
  return rtf.format(Math.round(diff / 86400), "day");
}
