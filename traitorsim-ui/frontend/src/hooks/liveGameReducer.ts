/**
 * Pure discriminated-union state machine for live gameplay WebSocket sessions.
 *
 * Guarantees ("No User Stuck" + Generation Fencing):
 * - Every connection attempt bumps ``generation``; stale socket events from
 *   prior generations are strictly ignored (fixes reconnect-clobber race).
 * - Missing token transitions immediately to explicit ``no_token`` state
 *   (never an infinite connecting spinner).
 * - Exhausted reconnect attempts transition to explicit ``error`` state with
 *   Retry & Leave actions.
 * - Pending decision is cleared on decision_made, action_ack, or game completion.
 * - Event & chat histories are bounded to prevent unbounded memory growth.
 */

import type {
  ChatMessage,
  GameEvent,
  LiveGameState,
  PendingDecision,
} from '../types/live';

export const MAX_LIVE_EVENTS = 500;
export const MAX_CHAT_MESSAGES = 500;
export const MAX_RECONNECT_ATTEMPTS = 5;

export type LiveConnectionState =
  | { kind: 'idle'; generation: number }
  | { kind: 'no_token'; generation: number; message: string }
  | { kind: 'connecting'; generation: number; attempt: number }
  | { kind: 'connected'; generation: number }
  | { kind: 'reconnecting'; generation: number; attempt: number; lastError: string | null }
  | { kind: 'error'; generation: number; message: string };

export interface LiveGameSessionState {
  connection: LiveConnectionState;
  gameState: LiveGameState | null;
  pendingDecision: PendingDecision | null;
  events: GameEvent[];
  chatMessages: ChatMessage[];
  waitingMessage: string | null;
  actionError: string | null;
}

export type LiveGameAction =
  | { type: 'CONNECT_START'; hasToken: boolean }
  | { type: 'MANUAL_RECONNECT'; hasToken: boolean }
  | { type: 'WS_OPENED'; generation: number }
  | { type: 'WS_CLOSED'; generation: number; code?: number; reason?: string }
  | { type: 'WS_ERROR'; generation: number; message: string }
  | { type: 'MSG_WAITING'; generation: number; message: string }
  | { type: 'MSG_GAME_STATE'; generation: number; gameState: LiveGameState }
  | { type: 'MSG_DECISION_REQUEST'; generation: number; decision: PendingDecision }
  | { type: 'MSG_DECISION_CLEARED'; generation: number; decisionId?: string }
  | { type: 'MSG_GAME_EVENT'; generation: number; event: GameEvent }
  | { type: 'MSG_CHAT'; generation: number; chat: ChatMessage }
  | { type: 'MSG_ACTION_ERROR'; generation: number; message: string }
  | { type: 'CLEAR_ACTION_ERROR' }
  | { type: 'MSG_SERVER_ERROR'; generation: number; message: string }
  | { type: 'DISCONNECT' };

export function createInitialLiveGameState(): LiveGameSessionState {
  return {
    connection: { kind: 'idle', generation: 0 },
    gameState: null,
    pendingDecision: null,
    events: [],
    chatMessages: [],
    waitingMessage: null,
    actionError: null,
  };
}

function appendBounded<T>(items: T[], item: T, maxLen: number): T[] {
  const next = [...items, item];
  return next.length > maxLen ? next.slice(next.length - maxLen) : next;
}

function isStale(state: LiveGameSessionState, generation: number): boolean {
  return generation !== state.connection.generation || state.connection.kind === 'idle';
}

export function liveGameReducer(
  state: LiveGameSessionState,
  action: LiveGameAction
): LiveGameSessionState {
  switch (action.type) {
    case 'CONNECT_START':
    case 'MANUAL_RECONNECT': {
      const nextGen = state.connection.generation + 1;
      if (!action.hasToken) {
        return {
          ...state,
          actionError: null,
          connection: {
            kind: 'no_token',
            generation: nextGen,
            message: 'No session token found. Please join or create a lobby again.',
          },
        };
      }
      return {
        ...state,
        actionError: null,
        connection: { kind: 'connecting', generation: nextGen, attempt: 1 },
      };
    }

    case 'DISCONNECT': {
      const nextGen = state.connection.generation + 1;
      return {
        ...state,
        actionError: null,
        connection: { kind: 'idle', generation: nextGen },
      };
    }

    case 'WS_OPENED': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        actionError: null,
        connection: { kind: 'connected', generation: action.generation },
      };
    }

    case 'WS_ERROR': {
      if (isStale(state, action.generation)) return state;
      const attempt =
        state.connection.kind === 'connecting' || state.connection.kind === 'reconnecting'
          ? state.connection.attempt
          : 1;
      return {
        ...state,
        connection: {
          kind: 'reconnecting',
          generation: action.generation,
          attempt,
          lastError: action.message,
        },
      };
    }

    case 'WS_CLOSED': {
      if (isStale(state, action.generation)) return state;
      // Auth failure (4001) should not spin forever reconnecting
      if (action.code === 4001) {
        return {
          ...state,
          connection: {
            kind: 'error',
            generation: action.generation,
            message: action.reason || 'Session token rejected by server.',
          },
        };
      }

      const prevAttempt =
        state.connection.kind === 'connecting' || state.connection.kind === 'reconnecting'
          ? state.connection.attempt
          : 0;
      const nextAttempt = prevAttempt + 1;

      if (nextAttempt > MAX_RECONNECT_ATTEMPTS) {
        return {
          ...state,
          connection: {
            kind: 'error',
            generation: action.generation,
            message:
              action.reason ||
              `Lost connection after ${MAX_RECONNECT_ATTEMPTS} attempts. Click Retry to reconnect.`,
          },
        };
      }

      return {
        ...state,
        connection: {
          kind: 'reconnecting',
          generation: action.generation,
          attempt: nextAttempt,
          lastError: action.reason || null,
        },
      };
    }

    case 'MSG_WAITING': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        waitingMessage: action.message,
      };
    }

    case 'MSG_GAME_STATE': {
      if (isStale(state, action.generation)) return state;
      const completed = action.gameState.status === 'completed';
      return {
        ...state,
        gameState: action.gameState,
        waitingMessage: null,
        actionError: null,
        pendingDecision: completed ? null : state.pendingDecision,
      };
    }

    case 'MSG_DECISION_REQUEST': {
      if (isStale(state, action.generation)) return state;
      if (state.gameState?.status === 'completed') return state;
      return {
        ...state,
        actionError: null,
        pendingDecision: action.decision,
      };
    }

    case 'MSG_DECISION_CLEARED': {
      if (isStale(state, action.generation)) return state;
      if (
        action.decisionId &&
        state.pendingDecision &&
        state.pendingDecision.id !== action.decisionId
      ) {
        return state;
      }
      return {
        ...state,
        actionError: null,
        pendingDecision: null,
      };
    }

    case 'MSG_GAME_EVENT': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        events: appendBounded(state.events, action.event, MAX_LIVE_EVENTS),
      };
    }

    case 'MSG_CHAT': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        chatMessages: appendBounded(state.chatMessages, action.chat, MAX_CHAT_MESSAGES),
      };
    }

    case 'MSG_ACTION_ERROR': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        actionError: action.message,
      };
    }

    case 'CLEAR_ACTION_ERROR': {
      if (state.actionError === null) return state;
      return {
        ...state,
        actionError: null,
      };
    }

    case 'MSG_SERVER_ERROR': {
      if (isStale(state, action.generation)) return state;
      return {
        ...state,
        connection: {
          kind: 'error',
          generation: action.generation,
          message: action.message,
        },
      };
    }

    default:
      return state;
  }
}

export function getLiveConnectionError(state: LiveGameSessionState): string | null {
  switch (state.connection.kind) {
    case 'no_token':
    case 'error':
      return state.connection.message;
    case 'reconnecting':
      return state.connection.lastError;
    default:
      return null;
  }
}

export function isLiveUserStuck(state: LiveGameSessionState): boolean {
  // User is NEVER stuck if they either have game state, an explicit error/no_token
  // screen with recovery buttons, or are actively connecting/reconnecting within cap.
  if (state.gameState !== null) return false;
  if (state.connection.kind === 'no_token' || state.connection.kind === 'error') {
    return false; // Actionable error screen with Retry/Back
  }
  if (state.connection.kind === 'reconnecting') {
    return state.connection.attempt > MAX_RECONNECT_ATTEMPTS;
  }
  return false;
}
