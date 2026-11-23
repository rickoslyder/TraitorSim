/**
 * World projection v1 — API-CONTRACT.md / TraitorSim3D
 */

export type ProjectionPhase =
  | 'breakfast'
  | 'mission'
  | 'social'
  | 'round_table'
  | 'turret'
  | 'final_firepit'
  | 'ended';

export interface PlayerProjection {
  id: string;
  display_name: string;
  alive: boolean;
  seat_index: number | null;
  role_visible: 'traitor' | 'faithful' | string | null;
  /** Additive: station around the fire once the finale has started; null/absent otherwise. */
  fire_station_index?: number | null;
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
  /** Additive: season staging (spatial canon) from the ruleset's world overlay. */
  world?: WorldStaging | null;
}

/** One room of the season's spatial canon (presentation only). */
export interface StagingRoom {
  location_id: string;
  label: string;
  layout: string;
  note?: string | null;
}

/** One finalist station; unit circle with the fire at (0, 0) and the host toward (0, -1). */
export interface FireStation {
  index: number;
  x: number;
  y: number;
  facing_deg: number;
}

export type FireLayoutId = 'seated_fire_circle' | 'standing_platform_arc' | 'manor_brazier_arc' | string;

export interface FireStaging {
  layout_id: FireLayoutId;
  participant_mode: string;
  site: string;
  host_position: string;
  /** Exactly one station per finalist; null until the finale starts. */
  stations?: FireStation[] | null;
}

/** Shared with the GM World Bible. Static overlay facts only: never roles or twist state. */
export interface WorldStaging {
  ruleset_id?: string | null;
  show_title?: string | null;
  location_name?: string | null;
  location_region?: string | null;
  host?: string | null;
  rooms: StagingRoom[];
  fire?: FireStaging | null;
}

export type RulesetFidelity = 'faithful' | 'approximate';

export const UE_PROJECTION_URL =
  'https://traitorsim.rbnk.uk/api/sessions/{session_id}/projection/world';

export function ueSessionIdCopyText(sessionId: string): string {
  return sessionId;
}