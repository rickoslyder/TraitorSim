import { describe, it, expect } from 'vitest';
import {
  createInitialLobbyViewState,
  lobbyViewReducer,
  MAX_SILENT_POLL_FAILURES,
  type LobbyData,
} from './lobbyViewReducer';

const SAMPLE_LOBBY: LobbyData = {
  game_id: 'game_1',
  name: 'Highlands',
  host_id: 'p1',
  max_players: 6,
  num_traitors: 1,
  rule_set: 'uk',
  status: 'waiting',
  players: [
    { player_id: 'p1', display_name: 'Alice', is_host: true, ready: false },
    { player_id: 'p2', display_name: 'Bob', is_host: false, ready: true },
  ],
};

describe('lobbyViewReducer', () => {
  it('surfaces error immediately when initial load fails (never trapped on loading)', () => {
    let state = createInitialLobbyViewState();
    state = lobbyViewReducer(state, {
      type: 'POLL_FAILED',
      generation: state.generation,
      message: 'Network error',
    });
    expect(state.kind).toBe('error');
  });

  it('ignores stale poll responses after retry bumps generation', () => {
    let state = createInitialLobbyViewState();
    const gen1 = state.generation;
    state = lobbyViewReducer(state, { type: 'RESET_OR_RETRY' });
    const gen2 = state.generation;
    expect(gen2).toBe(gen1 + 1);

    // Late failure from gen1 must not corrupt gen2 loading state
    state = lobbyViewReducer(state, {
      type: 'POLL_FAILED',
      generation: gen1,
      message: 'stale error',
    });
    expect(state.kind).toBe('loading');

    state = lobbyViewReducer(state, {
      type: 'POLL_SUCCESS',
      generation: gen2,
      lobby: SAMPLE_LOBBY,
      playerId: 'p1',
    });
    expect(state.kind).toBe('ready');
  });

  it('escalates repeated poll failures while ready into recoverable error state', () => {
    let state = createInitialLobbyViewState();
    const gen = state.generation;
    state = lobbyViewReducer(state, {
      type: 'POLL_SUCCESS',
      generation: gen,
      lobby: SAMPLE_LOBBY,
      playerId: 'p1',
    });
    expect(state.kind).toBe('ready');

    for (let i = 0; i < MAX_SILENT_POLL_FAILURES - 1; i++) {
      state = lobbyViewReducer(state, {
        type: 'POLL_FAILED',
        generation: gen,
        message: '503',
      });
      expect(state.kind).toBe('ready');
    }

    state = lobbyViewReducer(state, {
      type: 'POLL_FAILED',
      generation: gen,
      message: '503',
    });
    expect(state.kind).toBe('error');
  });

  it('transitions to started on in_progress status and error on server error status', () => {
    const state = createInitialLobbyViewState();
    const gen = state.generation;

    const started = lobbyViewReducer(state, {
      type: 'POLL_SUCCESS',
      generation: gen,
      lobby: { ...SAMPLE_LOBBY, status: 'in_progress' },
      playerId: 'p1',
    });
    expect(started.kind).toBe('started');

    const errored = lobbyViewReducer(state, {
      type: 'POLL_SUCCESS',
      generation: gen,
      lobby: { ...SAMPLE_LOBBY, status: 'error' },
      playerId: 'p1',
    });
    expect(errored.kind).toBe('error');
  });
});
