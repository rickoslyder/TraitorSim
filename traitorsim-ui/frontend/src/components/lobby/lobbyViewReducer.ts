/**
 * Pure discriminated-union state machine for LobbyView polling & actions.
 *
 * Prevents users from getting permanently trapped on "Loading lobby..."
 * when initial fetch fails or when the game errors/transitions out of waiting.
 */

import type { LobbyStatus } from '../../types/canonical';

export interface LobbyPlayerInfo {
  player_id: string;
  display_name: string;
  is_host: boolean;
  ready: boolean;
}

export interface LobbyData {
  game_id: string;
  name: string;
  host_id: string;
  max_players: number;
  num_traitors: number;
  rule_set: string;
  players: LobbyPlayerInfo[];
  status: LobbyStatus | string;
}

export type LobbyViewState =
  | { kind: 'loading'; generation: number }
  | {
      kind: 'ready';
      generation: number;
      lobby: LobbyData;
      isReady: boolean;
      actionBusy: boolean;
      actionError: string | null;
      consecutivePollFailures: number;
    }
  | { kind: 'started'; generation: number; lobby: LobbyData }
  | { kind: 'error'; generation: number; message: string; lastLobby: LobbyData | null };

export type LobbyViewAction =
  | { type: 'RESET_OR_RETRY' }
  | { type: 'POLL_SUCCESS'; generation: number; lobby: LobbyData; playerId: string }
  | { type: 'POLL_FAILED'; generation: number; message: string }
  | { type: 'ACTION_START' }
  | { type: 'READY_UPDATED'; isReady: boolean }
  | { type: 'START_SUCCEEDED' }
  | { type: 'ACTION_FAILED'; message: string };

export const MAX_SILENT_POLL_FAILURES = 3;

export function createInitialLobbyViewState(): LobbyViewState {
  return { kind: 'loading', generation: 1 };
}

export function lobbyViewReducer(
  state: LobbyViewState,
  action: LobbyViewAction
): LobbyViewState {
  switch (action.type) {
    case 'RESET_OR_RETRY':
      return { kind: 'loading', generation: state.generation + 1 };

    case 'POLL_SUCCESS': {
      if (action.generation !== state.generation) return state;
      if (state.kind === 'started') return state;

      const me = action.lobby.players.find((p) => p.player_id === action.playerId);
      const isReady = me ? me.ready : state.kind === 'ready' ? state.isReady : false;

      if (action.lobby.status === 'in_progress') {
        return { kind: 'started', generation: action.generation, lobby: action.lobby };
      }

      if (action.lobby.status === 'error') {
        return {
          kind: 'error',
          generation: action.generation,
          message: 'The game failed to start on the server.',
          lastLobby: action.lobby,
        };
      }

      return {
        kind: 'ready',
        generation: action.generation,
        lobby: action.lobby,
        isReady,
        actionBusy: state.kind === 'ready' ? state.actionBusy : false,
        actionError: state.kind === 'ready' ? state.actionError : null,
        consecutivePollFailures: 0,
      };
    }

    case 'POLL_FAILED': {
      if (action.generation !== state.generation) return state;
      if (state.kind === 'started') return state;

      // Never trap on initial loading screen on fetch error
      if (state.kind === 'loading') {
        return {
          kind: 'error',
          generation: action.generation,
          message: action.message,
          lastLobby: null,
        };
      }

      if (state.kind === 'ready') {
        const failures = state.consecutivePollFailures + 1;
        if (failures >= MAX_SILENT_POLL_FAILURES) {
          return {
            kind: 'error',
            generation: action.generation,
            message: action.message,
            lastLobby: state.lobby,
          };
        }
        return {
          ...state,
          consecutivePollFailures: failures,
          actionError: `Connection unstable (${failures}/${MAX_SILENT_POLL_FAILURES}): ${action.message}`,
        };
      }

      return {
        ...state,
        message: action.message,
      };
    }

    case 'ACTION_START': {
      if (state.kind !== 'ready') return state;
      return { ...state, actionBusy: true, actionError: null };
    }

    case 'READY_UPDATED': {
      if (state.kind !== 'ready') return state;
      return { ...state, isReady: action.isReady, actionBusy: false, actionError: null };
    }

    case 'START_SUCCEEDED': {
      if (state.kind !== 'ready') return state;
      return { kind: 'started', generation: state.generation, lobby: state.lobby };
    }

    case 'ACTION_FAILED': {
      if (state.kind !== 'ready') return state;
      return { ...state, actionBusy: false, actionError: action.message };
    }

    default:
      return state;
  }
}
