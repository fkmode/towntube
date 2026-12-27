"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from "react";

import { EditPublicationModal } from "@/components/EditPublicationModal";
import {
  IconAlert,
  IconCalendar,
  IconChevronLeft,
  IconChevronRight,
  IconClock,
  IconPlus,
} from "@/components/Icons";
import { useSession } from "@/components/SessionContext";
import { useSettings } from "@/components/SettingsContext";
import { useToast } from "@/components/Toast";
import { api, errorMessage } from "@/lib/api";
import {
  addDays,
  dayKey,
  dayNumber,
  formatDateTime,
  localTodayKey,
  mondayIndex,
  monthLabel,
  shortDayLabel,
  startOfMonthKey,
  weekdayShort,
  zonedDateAndTimeToUtcIso,
} from "@/lib/format";
import type { ListResponse, Publication } from "@/lib/types";

type CalView = "month" | "week";

function addMonths(dateKey: string, delta: number): string {
  const [y, m] = dateKey.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1 + delta, 1)).toISOString().slice(0, 10);
}

function localTimeHHmm(iso: string, tz: string): string {
  const d = new Date(iso);
  const parts: Record<string, string> = {};
  for (const p of new Intl.DateTimeFormat("en-GB", {
    timeZone: tz,
    hourCycle: "h23",
    hour: "2-digit",
    minute: "2-digit",
  }).formatToParts(d)) {
    parts[p.type] = p.value;
  }
  return `${String(Number(parts.hour) % 24).padStart(2, "0")}:${parts.minute}`;
}

function calendarDate(p: Publication): string | null {
  if (p.status === "SCHEDULED") return p.publish_at;
  if (p.status === "PUBLISHED") return p.published_at || p.publish_at;
  if (p.status === "DRAFT" && p.publish_at) return p.publish_at;
  return null;
}

export default function CalendarPage() {
  const { session } = useSession();
  const { timezone } = useSettings();
  const toast = useToast();

  const [items, setItems] = useState<Publication[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<CalView>("month");
  const [cursor, setCursor] = useState<string>("");
  const [editId, setEditId] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dragOverKey, setDragOverKey] = useState<string | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);

  const dragIdRef = useRef<string | null>(null);
  const lastDragEndRef = useRef<number>(0);

  const load = useCallback(async () => {
    try {
      const res = await api.get<ListResponse<Publication>>("/api/publications?limit=1000");
      setItems(res.items);
      setError(null);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => {
    if (!session?.authenticated) return;
    load();
  }, [session?.authenticated, load]);

  useEffect(() => {
    if (!cursor) setCursor(localTodayKey(timezone));
  }, [cursor, timezone]);

  const todayKey = useMemo(() => localTodayKey(timezone), [timezone, cursor, items.length]); // eslint-disable-line react-hooks/exhaustive-deps

  const byDate = useMemo(() => {
    const map: Record<string, Publication[]> = {};
    for (const p of items) {
      const iso = calendarDate(p);
      if (!iso) continue;
      const key = dayKey(iso, timezone);
      (map[key] ||= []).push(p);
    }
    for (const key of Object.keys(map)) {
      map[key].sort((a, b) => (calendarDate(a) || "").localeCompare(calendarDate(b) || ""));
    }
    return map;
  }, [items, timezone]);

  const scheduledCount = useMemo(() => items.filter((p) => p.status === "SCHEDULED").length, [items]);

  async function reschedule(pub: Publication, targetKey: string) {
    if (!pub.publish_at || pub.status !== "SCHEDULED" && pub.status !== "DRAFT") return;
    if (pub.status === "DRAFT") {
      toast.info("Ce brouillon a une date souhaitée : envoyez-le d'abord pour le programmer réellement.");
      return;
    }
    const originalKey = dayKey(pub.publish_at, timezone);
    if (targetKey === originalKey) return;
    const time = localTimeHHmm(pub.publish_at, timezone);
    const newIso = zonedDateAndTimeToUtcIso(targetKey, time, timezone);
    const previous = pub;
    setSavingId(pub.id);
    setItems((prev) => prev.map((p) => (p.id === pub.id ? { ...p, publish_at: newIso } : p)));
    try {
      const updated = await api.patch<Publication>(`/api/publications/${pub.id}`, { publish_at: newIso });
      setItems((prev) => prev.map((p) => (p.id === updated.id ? updated : p)));
      toast.success(`« ${updated.title} » reprogrammée au ${formatDateTime(updated.publish_at, timezone, true)}.`);
    } catch (err) {
      setItems((prev) => prev.map((p) => (p.id === previous.id ? previous : p)));
      toast.error(errorMessage(err));
    } finally {
      setSavingId(null);
    }
  }

  function onChipDragStart(e: DragEvent<HTMLButtonElement>, pub: Publication) {
    dragIdRef.current = pub.id;
    setDraggingId(pub.id);
    e.dataTransfer.setData("text/plain", pub.id);
    e.dataTransfer.effectAllowed = "move";
    // Custom drag image: the chip itself is fine, keep default ghost.
  }

  function onChipDragEnd() {
    lastDragEndRef.current = Date.now();
    dragIdRef.current = null;
    setDraggingId(null);
    setDragOverKey(null);
  }

  function allowDrop(e: DragEvent<HTMLElement>, key: string) {
    if (!dragIdRef.current) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    if (dragOverKey !== key) setDragOverKey(key);
  }

  function onDrop(e: DragEvent<HTMLElement>, key: string) {
    e.preventDefault();
    const id = e.dataTransfer.getData("text/plain") || dragIdRef.current;
    dragIdRef.current = null;
    setDraggingId(null);
    setDragOverKey(null);
    lastDragEndRef.current = Date.now();
    if (!id) return;
    const pub = items.find((p) => p.id === id);
    if (pub) reschedule(pub, key);
  }

  function renderChip(pub: Publication, compactWeek = false) {
    const iso = calendarDate(pub);
    if (!iso) return null;
    const draggable = pub.status === "SCHEDULED" && savingId !== pub.id;
    const cls = [
      "cal-chip",
      pub.status === "PUBLISHED" ? "published" : "",
      pub.status === "DRAFT" ? "draft" : "",
      draggable ? "draggable" : "clickable",
      draggingId === pub.id ? "dragging" : "",
    ]
      .filter(Boolean)
      .join(" ");
    return (
      <button
        key={pub.id}
        type="button"
        className={cls}
        draggable={draggable}
        onDragStart={(e) => {
          if (!draggable) {
            e.preventDefault();
            return;
          }
          onChipDragStart(e, pub);
        }}
        onDragEnd={onChipDragEnd}
        onClick={() => {
          if (Date.now() - lastDragEndRef.current < 250) return;
          setEditId(pub.id);
        }}
        title={`${pub.title} — ${formatDateTime(iso, timezone, true)}${draggable ? " (glisser pour déplacer)" : ""}`}
      >
        <span className="cal-chip-top">
          <IconClock width={11} height={11} />
          {localTimeHHmm(iso, timezone)}
          {pub.status === "PUBLISHED" ? " · publiée" : pub.status === "DRAFT" ? " · brouillon" : savingId === pub.id ? " · …" : ""}
        </span>
        <span className="cal-chip-title">{pub.title}</span>
      </button>
    );
  }

  const [cy, cm] = cursor ? cursor.split("-").map(Number) : [1970, 1];
  const monthIdx = (cm || 1) - 1;

  const monthDays = useMemo(() => {
    if (!cursor) return [] as { key: string; inMonth: boolean }[];
    const first = startOfMonthKey(cy, monthIdx);
    const start = addDays(first, -mondayIndex(first));
    return Array.from({ length: 42 }, (_, i) => {
      const key = addDays(start, i);
      return { key, inMonth: key.startsWith(`${cy}-${String(monthIdx + 1).padStart(2, "0")}`) };
    });
  }, [cursor, cy, monthIdx]);

  const weekStart = cursor ? addDays(cursor, -mondayIndex(cursor)) : "";
  const weekDays = useMemo(() => Array.from({ length: 7 }, (_, i) => addDays(weekStart || "1970-01-01", i)), [weekStart]);

  function goPrev() {
    if (!cursor) return;
    setCursor(view === "month" ? addMonths(cursor, -1) : addDays(cursor, -7));
  }
  function goNext() {
    if (!cursor) return;
    setCursor(view === "month" ? addMonths(cursor, 1) : addDays(cursor, 7));
  }
  function goToday() {
    setCursor(localTodayKey(timezone));
  }

  const editing = editId ? items.find((p) => p.id === editId) || null : null;

  const heading =
    view === "month"
      ? cursor
        ? monthLabel(cy, monthIdx)
        : ""
      : weekStart
        ? `Semaine du ${shortDayLabel(weekStart)} au ${shortDayLabel(addDays(weekStart, 6))}`
        : "";

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Calendrier</h1>
          <p>
            Vos publications programmées, en vue mois ou semaine. Glissez-déposez une vidéo programmée sur un autre jour pour la
            replanifier — l&apos;heure est conservée.
          </p>
        </div>
        <div className="page-actions">
          <Link href="/new" className="btn btn-primary">
            <IconPlus />
            Nouvelle publication
          </Link>
        </div>
      </div>

      {error ? (
        <div className="alert alert-error mb-16">
          <IconAlert />
          <div className="alert-body">{error}</div>
        </div>
      ) : null}

      <div className="cal-toolbar">
        <div className="cal-nav">
          <button type="button" className="icon-btn" onClick={goPrev} aria-label="Période précédente">
            <IconChevronLeft />
          </button>
          <button type="button" className="icon-btn" onClick={goNext} aria-label="Période suivante">
            <IconChevronRight />
          </button>
          <button type="button" className="btn btn-sm" onClick={goToday}>
            Aujourd&apos;hui
          </button>
          <span className="cal-month-label">{heading}</span>
        </div>
        <div className="row wrap">
          <span className="small muted">
            {scheduledCount} vidéo{scheduledCount > 1 ? "s" : ""} programmée{scheduledCount > 1 ? "s" : ""}
          </span>
          <div className="view-switch" role="tablist" aria-label="Vue du calendrier">
            <button type="button" className={view === "month" ? "active" : ""} onClick={() => setView("month")}>
              Mois
            </button>
            <button type="button" className={view === "week" ? "active" : ""} onClick={() => setView("week")}>
              Semaine
            </button>
          </div>
        </div>
      </div>

      {!loaded || !cursor ? (
        <div className="loading-screen">
          <span className="spinner lg" />
          <span>Chargement du calendrier…</span>
        </div>
      ) : view === "month" ? (
        <div className="cal-card">
          <div className="cal-weekdays">
            {["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"].map((d) => (
              <div key={d} className="cal-weekday">
                {d}
              </div>
            ))}
          </div>
          <div className="cal-grid">
            {monthDays.map(({ key, inMonth }) => {
              const dayItems = byDate[key] || [];
              return (
                <div
                  key={key}
                  className={`cal-cell${inMonth ? "" : " other"}${key === todayKey ? " today" : ""}${dragOverKey === key ? " drag-over" : ""}`}
                  onDragOver={(e) => allowDrop(e, key)}
                  onDragLeave={() => setDragOverKey((prev) => (prev === key ? null : prev))}
                  onDrop={(e) => onDrop(e, key)}
                >
                  <div className="cal-daynum">{dayNumber(key)}</div>
                  <div className="cal-items">{dayItems.map((p) => renderChip(p))}</div>
                </div>
              );
            })}
          </div>
        </div>
      ) : (
        <div className="cal-card">
          <div className="cal-week-scroll">
            <div className="cal-week">
              {weekDays.map((key) => {
                const dayItems = byDate[key] || [];
                return (
                  <div
                    key={key}
                    className={`cal-week-col${key === todayKey ? " today" : ""}${dragOverKey === key ? " drag-over" : ""}`}
                    onDragOver={(e) => allowDrop(e, key)}
                    onDragLeave={() => setDragOverKey((prev) => (prev === key ? null : prev))}
                    onDrop={(e) => onDrop(e, key)}
                  >
                    <div className="cal-week-head">
                      <span className="wd">{weekdayShort(key)}</span>
                      <span className="dn">{dayNumber(key)}</span>
                      <span className="small faint" style={{ marginLeft: "auto" }}>
                        {dayItems.length > 0 ? `${dayItems.length} vidéo${dayItems.length > 1 ? "s" : ""}` : ""}
                      </span>
                    </div>
                    <div className="cal-week-body">
                      {dayItems.length === 0 ? (
                        <div className="small faint" style={{ padding: "6px 4px" }}>
                          —
                        </div>
                      ) : (
                        dayItems.map((p) => renderChip(p, true))
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      )}

      <div className="cal-hint">
        <IconCalendar width={14} height={14} />
        <span>
          Glissez une carte violette (programmée) vers un autre jour pour la replanifier : la date est mise à jour sur YouTube via{" "}
          <code>videos.update</code>, sans renvoyer la vidéo. Sur mobile, touchez la carte pour modifier la date manuellement.
        </span>
      </div>

      {loaded && Object.keys(byDate).length === 0 ? (
        <div className="card mt-16">
          <div className="empty">
            <div className="empty-icon">
              <IconCalendar />
            </div>
            <strong>Aucune publication planifiée</strong>
            <p>Programmez une vidéo depuis « Nouvelle publication » ou depuis un brouillon pour la voir apparaître dans le calendrier.</p>
            <Link href="/new" className="btn btn-primary">
              <IconPlus />
              Nouvelle publication
            </Link>
          </div>
        </div>
      ) : null}

      {editing ? (
        <EditPublicationModal
          pub={editing}
          onClose={() => setEditId(null)}
          onSaved={(updated) => setItems((prev) => prev.map((p) => (p.id === updated.id ? updated : p)))}
        />
      ) : null}
    </>
  );
}
