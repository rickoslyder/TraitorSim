import { describe, it, expect } from 'vitest';
import {
  createInitialLiveGameState,
  isLiveUserStuck,
  liveGameReducer,
  MAX_CHAT_MESSAGES,
  MAX_LIVE_EVENTS,
  MAX_RECONNECT_ATTEMPTS,
  type LiveGameAction,
} from './liveGameReducer';

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('liveGameReducer', () => {
  it('transitions immediately to no_token (never infinite spinner) when token is missing', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: false });
    expect(state.connection.kind).toBe('no_token');
    expect(isLiveUserStuck(state)).toBe(false);
  });

  it('prevents stale socket close from clobbering active reconnected socket', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: true });
    const gen1 = state.connection.generation;
    state = liveGameReducer(state, { type: 'WS_OPENED', generation: gen1 });

    // User triggers manual reconnect -> gen2 opens
    state = liveGameReducer(state, { type: 'MANUAL_RECONNECT', hasToken: true });
    const gen2 = state.connection.generation;
    expect(gen2).toBe(gen1 + 1);
    state = liveGameReducer(state, { type: 'WS_OPENED', generation: gen2 });

    // Late close from gen1 arrives AFTER gen2 opened
    state = liveGameReducer(state, { type: 'WS_CLOSED', generation: gen1, code: 1006 });

    expect(state.connection).toEqual({ kind: 'connected', generation: gen2 });
  });

  it('stops reconnecting after MAX_RECONNECT_ATTEMPTS and surfaces actionable error', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: true });
    const gen = state.connection.generation;

    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS; i++) {
      state = liveGameReducer(state, { type: 'WS_CLOSED', generation: gen, code: 1006 });
    }
    expect(state.connection.kind).toBe('error');
    expect(isLiveUserStuck(state)).toBe(false);
  });

  it('stops immediately on auth close code 4001', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: true });
    const gen = state.connection.generation;

    state = liveGameReducer(state, {
      type: 'WS_CLOSED',
      generation: gen,
      code: 4001,
      reason: 'Invalid session token',
    });
    expect(state.connection.kind).toBe('error');
  });

  it('clears pendingDecision on completion or matching decision_id', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: true });
    const gen = state.connection.generation;

    state = liveGameReducer(state, {
      type: 'MSG_DECISION_REQUEST',
      generation: gen,
      decision: {
        id: 'dec-1',
        decision_type: 'vote',
        playerId: 'p1',
        timeout: 60,
        timeout_seconds: 60,
        deadline: new Date().toISOString(),
        context: {},
      },
    });
    expect(state.pendingDecision?.id).toBe('dec-1');

    // Non-matching decisionId clear ignored
    state = liveGameReducer(state, {
      type: 'MSG_DECISION_CLEARED',
      generation: gen,
      decisionId: 'dec-other',
    });
    expect(state.pendingDecision?.id).toBe('dec-1');

    // Matching clear resets pendingDecision
    state = liveGameReducer(state, {
      type: 'MSG_DECISION_CLEARED',
      generation: gen,
      decisionId: 'dec-1',
    });
    expect(state.pendingDecision).toBeNull();
  });

  it('keeps connection alive on recoverable MSG_ACTION_ERROR and clears it on state/action updates', () => {
    let state = createInitialLiveGameState();
    state = liveGameReducer(state, { type: 'CONNECT_START', hasToken: true });
    const gen = state.connection.generation;
    state = liveGameReducer(state, { type: 'WS_OPENED', generation: gen });
    expect(state.connection.kind).toBe('connected');

    state = liveGameReducer(state, {
      type: 'MSG_ACTION_ERROR',
      generation: gen,
      message: 'Target is not eligible',
    });
    expect(state.connection).toEqual({ kind: 'connected', generation: gen });
    expect(state.actionError).toBe('Target is not eligible');

    // Manual clear
    state = liveGameReducer(state, { type: 'CLEAR_ACTION_ERROR' });
    expect(state.actionError).toBeNull();

    // Cleared automatically on next game state update
    state = liveGameReducer(state, {
      type: 'MSG_ACTION_ERROR',
      generation: gen,
      message: 'Stale decision',
    });
    state = liveGameReducer(state, {
      type: 'MSG_GAME_STATE',
      generation: gen,
      gameState: {
        gameId: 'g1',
        day: 2,
        phase: 'roundtable',
        players: [],
        my_player_id: 'p1',
        prizePot: 2000,
        status: 'in_progress',
      },
    });
    expect(state.actionError).toBeNull();
    expect(state.connection.kind).toBe('connected');
  });

  it('chaos property test: 300 randomized disconnect/reorder sequences never trap user', () => {
    for (let seed = 1; seed <= 300; seed++) {
      const rng = mulberry32(seed);
      let state = createInitialLiveGameState();

      for (let step = 0; step < 35; step++) {
        const curGen = state.connection.generation;
        const gen = rng() < 0.7 ? curGen : Math.max(0, curGen - 1);
        const pick = Math.floor(rng() * 10);
        let action: LiveGameAction;

        switch (pick) {
          case 0:
            action = { type: 'CONNECT_START', hasToken: rng() < 0.85 };
            break;
          case 1:
            action = { type: 'MANUAL_RECONNECT', hasToken: rng() < 0.9 };
            break;
          case 2:
            action = { type: 'WS_OPENED', generation: gen };
            break;
          case 3:
            action = {
              type: 'WS_CLOSED',
              generation: gen,
              code: rng() < 0.15 ? 4001 : 1006,
            };
            break;
          case 4:
            action = { type: 'WS_ERROR', generation: gen, message: 'net fail' };
            break;
          case 5:
            action = {
              type: 'MSG_GAME_STATE',
              generation: gen,
              gameState: {
                gameId: 'g1',
                day: 1,
                phase: 'roundtable',
                players: [],
                my_player_id: 'p1',
                prizePot: 1000,
                status: rng() < 0.2 ? 'completed' : 'in_progress',
              },
            };
            break;
          case 6:
            action = {
              type: 'MSG_DECISION_REQUEST',
              generation: gen,
              decision: {
                id: `d-${step}`,
                decision_type: 'vote',
                playerId: 'p1',
                timeout: 30,
                timeout_seconds: 30,
                deadline: new Date().toISOString(),
                context: {},
              },
            };
            break;
          case 7:
            action = { type: 'MSG_DECISION_CLEARED', generation: gen };
            break;
          case 8:
            action = {
              type: 'MSG_GAME_EVENT',
              generation: gen,
              event: { id: `e-${step}`, type: 'PHASE_START', day: 1, phase: 'social', data: {} },
            };
            break;
          default:
            action = { type: 'DISCONNECT' };
        }

        const prevGen = state.connection.generation;
        state = liveGameReducer(state, action);

        expect(state.connection.generation).toBeGreaterThanOrEqual(prevGen);
        expect(isLiveUserStuck(state)).toBe(false);
        expect(state.events.length).toBeLessThanOrEqual(MAX_LIVE_EVENTS);
        expect(state.chatMessages.length).toBeLessThanOrEqual(MAX_CHAT_MESSAGES);
        if (state.gameState?.status === 'completed' && action.type === 'MSG_GAME_STATE') {
          expect(state.pendingDecision).toBeNull();
        }
      }
    }
  });
});
