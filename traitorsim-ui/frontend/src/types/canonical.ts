/**
 * Canonical game domain types, phase metadata, and normalizers.
 *
 * SINGLE SOURCE OF TRUTH for phases, roles, winners, and session statuses
 * across the entire TraitorSim frontend. Kept in lockstep with Python
 * ``src/traitorsim/core/enums.py`` and ``runner_manager.py`` (enforced by
 * ``scripts/check_architecture_ratchets.py``).
 */

// ============================================================================
// Phases
// ============================================================================

export const CANONICAL_PHASES = [
  'breakfast',
  'mission',
  'social',
  'roundtable',
  'turret',
] as const;

export type CanonicalPhase = (typeof CANONICAL_PHASES)[number];

/** Backward-compatible Phase union (includes backend snake_case spelling). */
export type Phase = CanonicalPhase | 'round_table';

/** Full lifecycle phases including setup and terminal state. */
export type LifecyclePhase = 'initialization' | CanonicalPhase | 'ended';

export interface PhaseMetadata {
  id: CanonicalPhase;
  label: string;
  recapTitle: string;
  icon: string;
  badgeColor: string;
  textColor: string;
  description: string;
}

export const PHASE_METADATA: Record<CanonicalPhase, PhaseMetadata> = {
  breakfast: {
    id: 'breakfast',
    label: 'Breakfast',
    recapTitle: 'Morning Reveal',
    icon: '🍳',
    badgeColor: 'bg-yellow-500',
    textColor: 'text-yellow-400',
    description: 'The players are gathering for breakfast...',
  },
  mission: {
    id: 'mission',
    label: 'Mission',
    recapTitle: 'The Mission',
    icon: '🎯',
    badgeColor: 'bg-green-500',
    textColor: 'text-blue-400',
    description: 'A mission is in progress...',
  },
  social: {
    id: 'social',
    label: 'Social',
    recapTitle: 'Social & Strategy',
    icon: '💬',
    badgeColor: 'bg-blue-500',
    textColor: 'text-purple-400',
    description: 'Players are discussing and forming alliances...',
  },
  roundtable: {
    id: 'roundtable',
    label: 'Round Table',
    recapTitle: 'The Round Table',
    icon: '🗳️',
    badgeColor: 'bg-purple-500',
    textColor: 'text-orange-400',
    description: 'The round table discussion is underway...',
  },
  turret: {
    id: 'turret',
    label: 'Turret',
    recapTitle: 'The Turret',
    icon: '🗡️',
    badgeColor: 'bg-red-500',
    textColor: 'text-red-400',
    description: 'Night has fallen. The Traitors are meeting...',
  },
};

const PHASE_ALIASES: Record<string, CanonicalPhase> = {
  breakfast: 'breakfast',
  mission: 'mission',
  social: 'social',
  roundtable: 'roundtable',
  round_table: 'roundtable',
  turret: 'turret',
};

const LIFECYCLE_PHASE_ALIASES: Record<string, LifecyclePhase> = {
  initialization: 'initialization',
  init: 'initialization',
  waiting: 'initialization',
  breakfast: 'breakfast',
  mission: 'mission',
  social: 'social',
  roundtable: 'roundtable',
  round_table: 'roundtable',
  turret: 'turret',
  game_ended: 'ended',
  ended: 'ended',
  complete: 'ended',
  completed: 'ended',
};

/**
 * Normalize any backend/report phase spelling to a canonical day-cycle Phase.
 * Handles 'round_table', 'STATE_ROUNDTABLE', case variance, and unknown values.
 */
export function normalizePhase(phase: string | null | undefined): CanonicalPhase {
  if (!phase) return 'breakfast';
  const cleaned = phase.trim().toLowerCase().replace(/^state_/, '');
  return PHASE_ALIASES[cleaned] ?? 'breakfast';
}

/**
 * Normalize any backend/report phase string to a full LifecyclePhase
 * (preserving initialization and ended states).
 */
export function normalizeLifecyclePhase(phase: string | null | undefined): LifecyclePhase {
  if (!phase) return 'initialization';
  const cleaned = phase.trim().toLowerCase().replace(/^state_/, '');
  return LIFECYCLE_PHASE_ALIASES[cleaned] ?? 'breakfast';
}

export function getPhaseMetadata(phase: string | null | undefined): PhaseMetadata {
  return PHASE_METADATA[normalizePhase(phase)];
}

// ============================================================================
// Roles & Winners
// ============================================================================

export type Role = 'FAITHFUL' | 'TRAITOR';

export function normalizeRole(role: string | null | undefined): Role | null {
  if (!role) return null;
  const upper = role.trim().toUpperCase();
  if (upper === 'FAITHFUL' || upper === 'TRAITOR') return upper;
  return null;
}

export type Winner = 'FAITHFUL' | 'TRAITORS' | 'UNKNOWN' | '';

export function normalizeWinner(winner: string | null | undefined): Winner {
  if (!winner) return 'UNKNOWN';
  const upper = winner.trim().toUpperCase();
  if (upper === 'FAITHFUL') return 'FAITHFUL';
  if (upper === 'TRAITOR' || upper === 'TRAITORS') return 'TRAITORS';
  return 'UNKNOWN';
}

// ============================================================================
// Runner & Lobby Lifecycle Statuses (mirror backend RunnerStatus & Lobby)
// ============================================================================

export const RUNNER_STATUSES = [
  'idle',
  'starting',
  'running',
  'stopping',
  'completed',
  'failed',
  'stopped',
] as const;

export type RunnerStatus = (typeof RUNNER_STATUSES)[number];

export function normalizeRunnerStatus(status: string | null | undefined): RunnerStatus {
  if (!status) return 'idle';
  const lower = status.trim().toLowerCase();
  return (RUNNER_STATUSES as readonly string[]).includes(lower)
    ? (lower as RunnerStatus)
    : 'idle';
}

export function isRunnerActive(status: RunnerStatus): boolean {
  return status === 'starting' || status === 'running' || status === 'stopping';
}

export type LobbyStatus = 'waiting' | 'starting' | 'in_progress' | 'completed' | 'error';
