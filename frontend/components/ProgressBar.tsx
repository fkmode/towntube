import type { PublicationStatus } from "@/lib/types";

export type ProgressTone = "blue" | "amber" | "green" | "red" | "purple";

export function ProgressBar({
  value,
  tone = "blue",
  showLabel = false,
}: {
  value: number;
  tone?: ProgressTone;
  showLabel?: boolean;
}) {
  const pct = Math.max(0, Math.min(100, Math.round(value)));
  const cls = tone === "blue" ? "progress" : `progress progress-${tone}`;
  if (showLabel) {
    return (
      <div className="progress-row">
        <div className={cls}>
          <span style={{ width: `${pct}%` }} />
        </div>
        <span className="progress-label">{pct}%</span>
      </div>
    );
  }
  return (
    <div className={cls}>
      <span style={{ width: `${pct}%` }} />
    </div>
  );
}

export function progressTone(status: PublicationStatus): ProgressTone {
  if (status === "FAILED") return "red";
  if (status === "PROCESSING") return "amber";
  if (status === "SCHEDULED") return "purple";
  if (status === "PUBLISHED") return "green";
  return "blue";
}
