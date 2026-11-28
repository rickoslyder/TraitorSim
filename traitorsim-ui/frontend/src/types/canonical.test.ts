import { describe, it, expect } from 'vitest';
import {
  CANONICAL_PHASES,
  PHASE_METADATA,
  RUNNER_STATUSES,
  getPhaseMetadata,
  isRunnerActive,
  normalizeLifecyclePhase,
  normalizePhase,
  normalizeRole,
  normalizeRunnerStatus,
  normalizeWinner,
} from './canonical';

describe('canonical domain contracts', () => {
  it('defines metadata for every canonical phase', () => {
    expect(CANONICAL_PHASES).toEqual([
      'breakfast',
      'mission',
      'social',
      'roundtable',
      'turret',
    ]);
    for (const phase of CANONICAL_PHASES) {
      const meta = PHASE_METADATA[phase];
      expect(meta.id).toBe(phase);
      expect(meta.label.length).toBeGreaterThan(0);
      expect(meta.icon.length).toBeGreaterThan(0);
      expect(meta.description.length).toBeGreaterThan(0);
    }
  });

  it('normalizes backend and historical phase spellings safely', () => {
    expect(normalizePhase('round_table')).toBe('roundtable');
    expect(normalizePhase('ROUNDTABLE')).toBe('roundtable');
    expect(normalizePhase('STATE_TURRET')).toBe('turret');
    expect(normalizePhase('unknown_drift')).toBe('breakfast');
    expect(normalizePhase(null)).toBe('breakfast');
    expect(getPhaseMetadata('round_table').id).toBe('roundtable');
  });

  it('normalizes full lifecycle phases including init and ended', () => {
    expect(normalizeLifecyclePhase('initialization')).toBe('initialization');
    expect(normalizeLifecyclePhase('game_ended')).toBe('ended');
    expect(normalizeLifecyclePhase('complete')).toBe('ended');
    expect(normalizeLifecyclePhase('round_table')).toBe('roundtable');
  });

  it('normalizes roles, winners, and runner statuses', () => {
    expect(normalizeRole('traitor')).toBe('TRAITOR');
    expect(normalizeRole('FAITHFUL')).toBe('FAITHFUL');
    expect(normalizeRole('spectator')).toBeNull();

    expect(normalizeWinner('TRAITOR')).toBe('TRAITORS');
    expect(normalizeWinner('faithful')).toBe('FAITHFUL');
    expect(normalizeWinner(null)).toBe('UNKNOWN');

    expect(RUNNER_STATUSES).toContain('stopping');
    expect(normalizeRunnerStatus('RUNNING')).toBe('running');
    expect(normalizeRunnerStatus('bogus')).toBe('idle');
    expect(isRunnerActive('starting')).toBe(true);
    expect(isRunnerActive('stopping')).toBe(true);
    expect(isRunnerActive('stopped')).toBe(false);
  });
});
