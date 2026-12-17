/** Stage simplification (presentation only). The product flow keeps every internal stage, code, owner, clock and
 * history; the screen shows fewer, plainer milestones. CONTACT_PENDING + CONTACTED share "Contact", DOCS_PENDING +
 * DOCS_RECEIVED share "Documents", EVIDENCE_SUBMITTED + VERIFIED share "Evidence and verification". FOLLOW_UP is a call
 * and follow-up record, not a milestone: an old record on it is shown as the Contact milestone's legacy sub-status. */
import type { FlowStage } from "./sourcingApi";

export interface Milestone { key: string; label: string; codes: string[]; sub: string | null }

const GROUPS: { key: string; label: string; codes: string[] }[] = [
  { key: "contact", label: "Contact", codes: ["CONTACT_PENDING", "CONTACTED"] },
  { key: "documents", label: "Documents", codes: ["DOCS_PENDING", "DOCS_RECEIVED"] },
  { key: "evidence", label: "Evidence and verification", codes: ["EVIDENCE_SUBMITTED", "VERIFIED"] },
];

export function milestonesOf(flow: FlowStage[], current: string): Milestone[] {
  const out: Milestone[] = [];
  const seen = new Set<string>();
  for (const s of flow) {
    if (s.code === "FOLLOW_UP") continue;
    const g = GROUPS.find((x) => x.codes.includes(s.code));
    if (!g) { out.push({ key: s.code, label: s.label, codes: [s.code], sub: null }); continue; }
    if (seen.has(g.key)) continue;
    seen.add(g.key);
    const codes = flow.filter((f) => g.codes.includes(f.code)).map((f) => f.code);
    out.push({ key: g.key, label: g.label, codes, sub: null });
  }
  return out.map((m) => {
    const hit = m.codes.length > 1 ? m.codes.find((c) => c === current) : undefined;
    return hit ? { ...m, sub: flow.find((f) => f.code === hit)?.label ?? null } : m;
  });
}

/** Index of the milestone that holds the current stage (a legacy FOLLOW_UP record stays on the previous milestone). */
export function activeMilestone(ms: Milestone[], flow: FlowStage[], current: string): number {
  if (current === "FOLLOW_UP") {
    const prior = flow.slice(0, flow.findIndex((f) => f.code === "FOLLOW_UP")).reverse().find((f) => f.code !== "FOLLOW_UP");
    return Math.max(0, ms.findIndex((m) => prior && m.codes.includes(prior.code)));
  }
  return Math.max(0, ms.findIndex((m) => m.codes.includes(current)));
}
