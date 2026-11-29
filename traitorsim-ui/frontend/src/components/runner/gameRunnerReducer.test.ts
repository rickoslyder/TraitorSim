import { describe, it, expect } from 'vitest';
import {
  createInitialGameRunnerState,
  gameRunnerReducer,
  MAX_RUNNER_LOG_LINES,
  type GameRunnerAction,
} from './gameRunnerReducer';

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('gameRunnerReducer', () => {
  it('ignores stale-generation WebSocket events after close/reopen', () => {
    let state = createInitialGameRunnerState();
    state = gameRunnerReducer(state, { type: 'OPEN_MODAL', generation: 1 });
    const gen1 = state.connection.generation;
    expect(gen1).toBe(1);
    state = gameRunnerReducer(state, { type: 'WS_OPENED', generation: gen1 });
    expect(state.connection.kind).toBe('connected');

    // Close and reopen with a generation gap (as in React StrictMode cleanup) -> adopts caller gen
    state = gameRunnerReducer(state, { type: 'CLOSE_MODAL', generation: 2 });
    state = gameRunnerReducer(state, { type: 'OPEN_MODAL', generation: 4 });
    const gen2 = state.connection.generation;
    expect(gen2).toBe(4);
    state = gameRunnerReducer(state, { type: 'WS_OPENED', generation: gen2 });

    // Stale close and stale log from gen1 must be completely ignored
    state = gameRunnerReducer(state, {
      type: 'WS_CLOSED',
      generation: gen1,
      reason: 'stale',
      willReconnect: true,
      nextAttempt: 2,
    });
    state = gameRunnerReducer(state, {
      type: 'WS_LOG',
      generation: gen1,
      line: 'stale line',
      timestamp: '00:00:00',
    });

    expect(state.connection).toEqual({ kind: 'connected', generation: gen2 });
    expect(state.logs).toHaveLength(0);
  });

  it('reverts status from stopping on STOP_FAILED so controls never stay permanently disabled', () => {
    let state = createInitialGameRunnerState();
    state = gameRunnerReducer(state, { type: 'OPEN_MODAL', generation: 1 });
    state = gameRunnerReducer(state, {
      type: 'WS_STATUS',
      generation: 1,
      payload: { id: 'g1', status: 'running', generation: 1 },
    });
    expect(state.metrics.status).toBe('running');

    state = gameRunnerReducer(state, { type: 'STOP_REQUESTED' });
    expect(state.metrics.status).toBe('stopping');
    expect(state.preStopStatus).toBe('running');

    state = gameRunnerReducer(state, { type: 'STOP_FAILED', error: '500 Internal Error' });
    expect(state.metrics.status).toBe('running');
    expect(state.mutationError).toBe('500 Internal Error');
    expect(state.preStopStatus).toBeNull();

    // Also preserves starting -> stopping -> starting on STOP_FAILED
    state = gameRunnerReducer(state, { type: 'START_REQUESTED' });
    expect(state.metrics.status).toBe('starting');
    state = gameRunnerReducer(state, { type: 'STOP_REQUESTED' });
    expect(state.metrics.status).toBe('stopping');
    state = gameRunnerReducer(state, { type: 'STOP_FAILED', error: 'timeout' });
    expect(state.metrics.status).toBe('starting');
  });

  it('deduplicates replayed log lines on reconnect and enforces MAX_RUNNER_LOG_LINES', () => {
    let state = createInitialGameRunnerState();
    state = gameRunnerReducer(state, { type: 'OPEN_MODAL', generation: 1 });
    const gen = state.connection.generation;

    state = gameRunnerReducer(state, {
      type: 'WS_LOG',
      generation: gen,
      line: 'DAY 1 started',
      timestamp: '10:00:00',
    });
    // Replay on reconnect should NOT duplicate
    state = gameRunnerReducer(state, {
      type: 'WS_LOG',
      generation: gen,
      line: 'DAY 1 started',
      timestamp: '10:00:05',
      replay: true,
    });
    expect(state.logs).toHaveLength(1);

    // Overflow cap test
    for (let i = 0; i < MAX_RUNNER_LOG_LINES + 50; i++) {
      state = gameRunnerReducer(state, {
        type: 'WS_LOG',
        generation: gen,
        line: `log-${i}`,
        timestamp: '10:00:06',
      });
    }
    expect(state.logs.length).toBe(MAX_RUNNER_LOG_LINES);
    expect(state.logs[state.logs.length - 1].text).toBe(`log-${MAX_RUNNER_LOG_LINES + 49}`);
  });

  it('ignores out-of-order status snapshots from older run generations', () => {
    let state = createInitialGameRunnerState();
    state = gameRunnerReducer(state, { type: 'OPEN_MODAL', generation: 1 });
    const gen = state.connection.generation;

    state = gameRunnerReducer(state, {
      type: 'WS_STATUS',
      generation: gen,
      payload: { id: 'g2', status: 'running', generation: 2, current_day: 2 },
    });
    state = gameRunnerReducer(state, {
      type: 'WS_STATUS',
      generation: gen,
      payload: { id: 'g1', status: 'failed', generation: 1, current_day: 1 },
    });

    expect(state.metrics.gameId).toBe('g2');
    expect(state.metrics.status).toBe('running');
    expect(state.metrics.runGeneration).toBe(2);
  });

  it('chaos property test: 200 randomized out-of-order sequences preserve invariants', () => {
    for (let seed = 1; seed <= 200; seed++) {
      const rng = mulberry32(seed);
      let state = createInitialGameRunnerState();

      for (let step = 0; step < 30; step++) {
        const currentGen = state.connection.generation;
        const staleGen = Math.max(0, currentGen - 1);
        const pick = Math.floor(rng() * 11);
        let action: GameRunnerAction;

        switch (pick) {
          case 0:
            action = { type: 'OPEN_MODAL', generation: currentGen + 1 };
            break;
          case 1:
            action = { type: 'CLOSE_MODAL', generation: currentGen + 1 };
            break;
          case 2:
            action = { type: 'WS_OPENED', generation: rng() < 0.7 ? currentGen : staleGen };
            break;
          case 3:
            action = {
              type: 'WS_LOG',
              generation: rng() < 0.7 ? currentGen : staleGen,
              line: `event-${step}`,
              timestamp: '00:00',
              replay: rng() < 0.3,
            };
            break;
          case 4:
            action = {
              type: 'WS_CLOSED',
              generation: rng() < 0.7 ? currentGen : staleGen,
              reason: 'drop',
              willReconnect: rng() < 0.8,
              nextAttempt: 2,
            };
            break;
          case 5:
            action = {
              type: 'WS_ERROR',
              generation: rng() < 0.7 ? currentGen : staleGen,
              reason: 'net err',
            };
            break;
          case 6:
            action = { type: 'START_REQUESTED' };
            break;
          case 7:
            action = { type: 'START_FAILED', error: '409 conflict' };
            break;
          case 8:
            action = { type: 'STOP_REQUESTED' };
            break;
          case 9:
            action = {
              type: 'WS_STATUS',
              generation: currentGen,
              payload: {
                status: rng() < 0.5 ? 'running' : 'completed',
                generation: state.metrics.runGeneration + (rng() < 0.5 ? 1 : 0),
                current_phase: rng() < 0.5 ? 'round_table' : 'turret',
              },
            };
            break;
          default:
            action = { type: 'CLEAR_LOGS' };
        }

        const prevGen = state.connection.generation;
        state = gameRunnerReducer(state, action);

        // Invariant 1: Connection generation is monotonic
        expect(state.connection.generation).toBeGreaterThanOrEqual(prevGen);
        // Invariant 2: Logs are strictly bounded
        expect(state.logs.length).toBeLessThanOrEqual(MAX_RUNNER_LOG_LINES);
        // Invariant 3: Closed modal stays closed until OPEN_MODAL
        if (action.type === 'CLOSE_MODAL') {
          expect(state.connection.kind).toBe('closed');
        }
      }
    }
  });
});
