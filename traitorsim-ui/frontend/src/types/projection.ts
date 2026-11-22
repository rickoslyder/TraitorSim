/**
 * World projection v1 — API-CONTRACT.md / TraitorSim3D
 */

export type ProjectionPhase =
  | 'breakfast'
  | 'mission'
  | 'social'
  | 'round_table'
  | 'turret'
  | 'ended';

export interface PlayerProjection {
  id: string;
  display_name: string;
  alive: boolean;
  seat_index: number | null;
  role_visible: 'traitor' | 'faithful' | string | null;
}

export interface WorldProjection {
  schema_version: string;
  session_id: string;
  day: number;
  phase: ProjectionPhase;
  location_id: string;
  players: PlayerProjection[];
  prize_pot: number;
  alive_count: number;
  /** Additive: active ruleset profile id (e.g. `uk_s3`). Absent/null on older sources. */
  ruleset_id?: string | null;
  /** Additive: human-readable ruleset title. */
  ruleset_title?: string | null;
  /** Additive: prize currency of the active ruleset (ISO code, e.g. `GBP`). */
  ruleset_currency?: string | null;
  /** Additive: computed ruleset fidelity label (see docs/rulesets.md). */
  ruleset_fidelity?: RulesetFidelity | null;
  /** Additive: who the prize is for. `charity` = winners play for their chosen charities. */
  ruleset_prize_beneficiary?: 'personal' | 'charity' | null;
}

export type RulesetFidelity = 'faithful' | 'approximate';

export const UE_PROJECTION_URL =
  'https://traitorsim.rbnk.uk/api/sessions/{session_id}/projection/world';

export function ueSessionIdCopyText(sessionId: string): string {
  return sessionId;
}