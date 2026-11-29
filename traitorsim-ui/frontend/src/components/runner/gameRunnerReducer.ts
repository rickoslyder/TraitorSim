/**
 * Pure discriminated-union state machine for the GameRunner modal.
 *
 * Guarantees:
 * - Generation-fenced WebSocket lifecycle (stale sockets/timers can never
 *   mutate active connection state or append logs after close/reopen)
 * - Bounded log ring buffer (MAX_RUNNER_LOG_LINES)
 * - Log replay deduplication on reconnect
 * - Explicit surfacing of start/stop errors (never silently dropped)
 */

import {
  isRunnerActive,
  normalizePhase,
  normalizeRunnerStatus,
  type RunnerStatus,
} from '../../types/canonical';

export const MAX_RUNNER_LOG_LINES = 2000;

export interface LogLine {
  timestamp: string;
  text: string;
}

export type RunnerConnectionState =
  | { kind: 'closed'; generation: number }
  | { kind: 'connecting'; generation: number; attempt: number }
  | { kind: 'connected'; generation: number }
  | { kind: 'reconnecting'; generation: number; attempt: number; reason: string };

export interface RunnerMetrics {
  gameId: string | null;
  status: RunnerStatus;
  runGeneration: number;
  currentDay: number;
  currentPhase: string;
  alivePlayers: number;
  prizePot: number;
  winner: string | null;
  error: string | null;
  logLineCount: number;
}

export interface GameRunnerState {
  connection: RunnerConnectionState;
  metrics: RunnerMetrics;
  preStopStatus: RunnerStatus | null;
  logs: LogLine[];
  autoScroll: boolean;
  mutationError: string | null;
}

export interface ServerStatusPayload {
  id?: string;
  game_id?: string | null;
  status?: string | null;
  generation?: number;
  current_day?: number;
  current_phase?: string;
  alive_players?: number;
  prize_pot?: number;
  winner?: string | null;
  error?: string | null;
  log_line_count?: number;
}

export type GameRunnerAction =
  | { type: 'OPEN_MODAL'; generation: number }
  | { type: 'CLOSE_MODAL'; generation: number }
  | { type: 'WS_CONNECTING'; generation: number; attempt: number }
  | { type: 'WS_OPENED'; generation: number }
  | { type: 'WS_LOG'; generation: number; line: string; timestamp: string; replay?: boolean }
  | { type: 'WS_STATUS'; generation: number; payload: ServerStatusPayload }
  | { type: 'WS_COMPLETE'; generation: number; payload?: ServerStatusPayload }
  | { type: 'WS_CLOSED'; generation: number; reason: string; willReconnect: boolean; nextAttempt: number }
  | { type: 'WS_ERROR'; generation: number; reason: string }
  | { type: 'HTTP_STATUS_SYNC'; payload: ServerStatusPayload }
  | { type: 'START_REQUESTED' }
  | { type: 'START_FAILED'; error: string }
  | { type: 'STOP_REQUESTED' }
  | { type: 'STOP_FAILED'; error: string }
  | { type: 'CLEAR_LOGS' }
  | { type: 'CLEAR_ERROR' }
  | { type: 'SET_AUTO_SCROLL'; value: boolean };

export function createInitialGameRunnerState(): GameRunnerState {
  return {
    connection: { kind: 'closed', generation: 0 },
    metrics: {
      gameId: null,
      status: 'idle',
      runGeneration: 0,
      currentDay: 0,
      currentPhase: '',
      alivePlayers: 0,
      prizePot: 0,
      winner: null,
      error: null,
      logLineCount: 0,
    },
    preStopStatus: null,
    logs: [],
    autoScroll: true,
    mutationError: null,
  };
}

function mergeMetrics(prev: RunnerMetrics, payload: ServerStatusPayload): RunnerMetrics {
  const incomingGen = payload.generation ?? prev.runGeneration;
  // Ignore out-of-order status snapshots from an older server run generation
  if (payload.generation !== undefined && payload.generation < prev.runGeneration) {
    return prev;
  }

  const nextStatus = payload.status ? normalizeRunnerStatus(payload.status) : prev.status;
  return {
    gameId: payload.id ?? payload.game_id ?? prev.gameId,
    status: nextStatus,
    runGeneration: incomingGen,
    currentDay: payload.current_day ?? prev.currentDay,
    currentPhase: payload.current_phase ? normalizePhase(payload.current_phase) : prev.currentPhase,
    alivePlayers: payload.alive_players ?? prev.alivePlayers,
    prizePot: payload.prize_pot ?? prev.prizePot,
    winner: payload.winner !== undefined ? payload.winner : prev.winner,
    error: payload.error !== undefined ? payload.error : prev.error,
    logLineCount: payload.log_line_count ?? prev.logLineCount,
  };
}

function appendBoundedLog(logs: LogLine[], entry: LogLine, replay?: boolean): LogLine[] {
  if (replay && logs.length > 0 && logs[logs.length - 1].text === entry.text) {
    return logs;
  }
  if (replay && logs.some((l) => l.text === entry.text)) {
    return logs;
  }
  const next = [...logs, entry];
  if (next.length > MAX_RUNNER_LOG_LINES) {
    return next.slice(next.length - MAX_RUNNER_LOG_LINES);
  }
  return next;
}

export function gameRunnerReducer(
  state: GameRunnerState,
  action: GameRunnerAction
): GameRunnerState {
  switch (action.type) {
    case 'OPEN_MODAL': {
      // Single-owner generation counter lives in caller (generationRef); adopt monotonically
      if (action.generation < state.connection.generation) return state;
      return {
        ...state,
        connection: { kind: 'connecting', generation: action.generation, attempt: 1 },
        mutationError: null,
      };
    }

    case 'CLOSE_MODAL': {
      if (action.generation < state.connection.generation) return state;
      return {
        ...state,
        connection: { kind: 'closed', generation: action.generation },
      };
    }

    case 'WS_CONNECTING': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      return {
        ...state,
        connection: {
          kind: 'connecting',
          generation: action.generation,
          attempt: action.attempt,
        },
      };
    }

    case 'WS_OPENED': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      return {
        ...state,
        connection: { kind: 'connected', generation: action.generation },
      };
    }

    case 'WS_LOG': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      return {
        ...state,
        logs: appendBoundedLog(
          state.logs,
          { timestamp: action.timestamp, text: action.line },
          action.replay
        ),
      };
    }

    case 'WS_STATUS': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      const nextMetrics = mergeMetrics(state.metrics, action.payload);
      return {
        ...state,
        metrics: nextMetrics,
        preStopStatus: nextMetrics.status === 'stopping' ? state.preStopStatus : null,
      };
    }

    case 'WS_COMPLETE': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      return {
        ...state,
        preStopStatus: null,
        metrics: action.payload
          ? mergeMetrics(state.metrics, { ...action.payload, status: 'completed' })
          : { ...state.metrics, status: 'completed' },
      };
    }

    case 'WS_CLOSED': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
      return {
        ...state,
        connection: action.willReconnect
          ? {
              kind: 'reconnecting',
              generation: action.generation,
              attempt: action.nextAttempt,
              reason: action.reason,
            }
          : { kind: 'closed', generation: action.generation },
      };
    }

    case 'WS_ERROR': {
      if (action.generation !== state.connection.generation) return state;
      if (state.connection.kind === 'closed') return state;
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
          reason: action.reason,
        },
      };
    }

    case 'HTTP_STATUS_SYNC': {
      const nextMetrics = mergeMetrics(state.metrics, action.payload);
      return {
        ...state,
        metrics: nextMetrics,
        preStopStatus: nextMetrics.status === 'stopping' ? state.preStopStatus : null,
      };
    }

    case 'START_REQUESTED': {
      return {
        ...state,
        logs: [],
        mutationError: null,
        preStopStatus: null,
        metrics: {
          ...state.metrics,
          status: 'starting',
          winner: null,
          error: null,
        },
      };
    }

    case 'START_FAILED': {
      return {
        ...state,
        mutationError: action.error,
        preStopStatus: null,
        metrics: {
          ...state.metrics,
          status: state.metrics.status === 'starting' ? 'failed' : state.metrics.status,
        },
      };
    }

    case 'STOP_REQUESTED': {
      const active = isRunnerActive(state.metrics.status);
      return {
        ...state,
        mutationError: null,
        preStopStatus:
          active && state.metrics.status !== 'stopping'
            ? state.metrics.status
            : state.preStopStatus,
        metrics: active
          ? { ...state.metrics, status: 'stopping' }
          : state.metrics,
      };
    }

    case 'STOP_FAILED': {
      const revertedStatus: RunnerStatus =
        state.metrics.status === 'stopping'
          ? state.preStopStatus && state.preStopStatus !== 'stopping'
            ? state.preStopStatus
            : 'running'
          : state.metrics.status;
      return {
        ...state,
        mutationError: action.error,
        preStopStatus: null,
        metrics: {
          ...state.metrics,
          status: revertedStatus,
        },
      };
    }

    case 'CLEAR_LOGS':
      return { ...state, logs: [] };

    case 'CLEAR_ERROR':
      return { ...state, mutationError: null };

    case 'SET_AUTO_SCROLL':
      return { ...state, autoScroll: action.value };

    default:
      return state;
  }
}

export function isRunnerRunningState(state: GameRunnerState): boolean {
  return isRunnerActive(state.metrics.status);
}
