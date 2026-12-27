import { PRIVACY_LABELS, STATUS_LABELS, THUMB_LABELS } from "@/lib/format";
import type { PublicationStatus } from "@/lib/types";

export function StatusBadge({ status }: { status: PublicationStatus }) {
  return (
    <span className={`badge badge-${status.toLowerCase()}`}>
      <span className="badge-dot" />
      {STATUS_LABELS[status] ?? status}
    </span>
  );
}

export function PrivacyBadge({ privacy }: { privacy: string }) {
  const label = PRIVACY_LABELS[privacy as keyof typeof PRIVACY_LABELS] ?? privacy;
  return <span className={`badge badge-${privacy}`}>{label}</span>;
}

export function ThumbBadge({ status }: { status: string }) {
  if (!status || status === "NONE" || status === "SENT") return null;
  return (
    <span className={`badge badge-thumb-${status}`}>
      {THUMB_LABELS[status] ?? status}
    </span>
  );
}

export function SimBadge() {
  return <span className="badge badge-sim">Simulation</span>;
}
