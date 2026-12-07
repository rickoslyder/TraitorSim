/**
 * GameRunner - Run and monitor game simulations in real-time.
 *
 * Uses a pure discriminated-union reducer (`gameRunnerReducer`) with monotonic
 * WebSocket generation fencing, bounded log ring buffer, replay deduplication,
 * and explicit error surfacing so users never get stuck in stale states.
 */

import { useEffect, useRef, useCallback, useReducer } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { useRunStatus, useStartGame, useStopGame, useSyncGames } from '../../api/hooks';
import { getPhaseMetadata } from '../../types/canonical';
import { CastleBroadcastPanel } from '../broadcast/CastleBroadcastPanel';
import {
  createInitialGameRunnerState,
  gameRunnerReducer,
  isRunnerRunningState,
  type ServerStatusPayload,
} from './gameRunnerReducer';

interface GameRunnerProps {
  isOpen: boolean;
  onClose: () => void;
}

interface WebSocketMessage {
  type: 'status' | 'log' | 'heartbeat' | 'complete';
  data?: ServerStatusPayload & {
    line?: string;
    replay?: boolean;
  };
}

export function GameRunner({ isOpen, onClose }: GameRunnerProps) {
  const [state, dispatch] = useReducer(gameRunnerReducer, undefined, createInitialGameRunnerState);
  const logsEndRef = useRef<HTMLDivElement>(null);
  const logsContainerRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const generationRef = useRef<number>(0);

  // API hooks
  const { data: runStatus, refetch: refetchStatus } = useRunStatus();
  const startGameMutation = useStartGame();
  const stopGameMutation = useStopGame();
  const syncGamesMutation = useSyncGames();

  // Keep reducer synced with HTTP status query
  useEffect(() => {
    if (runStatus) {
      dispatch({ type: 'HTTP_STATUS_SYNC', payload: runStatus });
    }
  }, [runStatus]);

  // Auto-scroll to bottom when new logs arrive
  useEffect(() => {
    if (state.autoScroll && logsEndRef.current) {
      logsEndRef.current.scrollIntoView({ behavior: 'smooth' });
    }
  }, [state.logs, state.autoScroll]);

  // Detect manual scroll
  const handleScroll = useCallback(() => {
    if (logsContainerRef.current) {
      const { scrollTop, scrollHeight, clientHeight } = logsContainerRef.current;
      const isAtBottom = scrollHeight - scrollTop - clientHeight < 50;
      dispatch({ type: 'SET_AUTO_SCROLL', value: isAtBottom });
    }
  }, []);

  // Store refs for callbacks to avoid re-creating WebSocket on every render
  const refetchStatusRef = useRef(refetchStatus);
  const syncGamesMutationRef = useRef(syncGamesMutation);

  useEffect(() => {
    refetchStatusRef.current = refetchStatus;
    syncGamesMutationRef.current = syncGamesMutation;
  }, [refetchStatus, syncGamesMutation]);

  // Generation-fenced WebSocket lifecycle (generationRef is the single counter owner)
  useEffect(() => {
    if (!isOpen) {
      const gen = generationRef.current + 1;
      generationRef.current = gen;
      dispatch({ type: 'CLOSE_MODAL', generation: gen });
      return;
    }

    const gen = generationRef.current + 1;
    generationRef.current = gen;
    dispatch({ type: 'OPEN_MODAL', generation: gen });

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/api/games/run/ws`;
    let reconnectTimeout: ReturnType<typeof setTimeout> | null = null;
    let isClosing = false;
    let attempt = 1;

    const connect = () => {
      if (isClosing || generationRef.current !== gen) return;

      dispatch({ type: 'WS_CONNECTING', generation: gen, attempt });
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        if (isClosing || generationRef.current !== gen) {
          ws.close();
          return;
        }
        attempt = 1;
        dispatch({ type: 'WS_OPENED', generation: gen });
      };

      ws.onmessage = (event) => {
        if (isClosing || generationRef.current !== gen) return;
        if (typeof event.data === 'string' && event.data.trim() === 'pong') {
          return;
        }
        try {
          const message: WebSocketMessage = JSON.parse(event.data);

          if (message.type === 'log' && message.data?.line) {
            const timestamp = new Date().toLocaleTimeString();
            dispatch({
              type: 'WS_LOG',
              generation: gen,
              line: message.data.line,
              timestamp,
              replay: message.data.replay,
            });
          } else if (message.type === 'status' && message.data) {
            dispatch({ type: 'WS_STATUS', generation: gen, payload: message.data });
            refetchStatusRef.current();
          } else if (message.type === 'complete') {
            dispatch({ type: 'WS_COMPLETE', generation: gen, payload: message.data });
            refetchStatusRef.current();
            syncGamesMutationRef.current.mutate();
          }
        } catch (e) {
          console.error('Failed to parse WebSocket message:', e);
        }
      };

      ws.onclose = (event) => {
        if (generationRef.current !== gen) return;
        if (wsRef.current === ws) {
          wsRef.current = null;
        }
        const nextAttempt = attempt + 1;
        dispatch({
          type: 'WS_CLOSED',
          generation: gen,
          reason: event.reason || 'Connection closed',
          willReconnect: !isClosing,
          nextAttempt,
        });
        if (!isClosing) {
          attempt = nextAttempt;
          const delayMs = Math.min(2000 * Math.pow(1.5, Math.min(nextAttempt - 1, 4)), 10000);
          reconnectTimeout = setTimeout(connect, delayMs);
        }
      };

      ws.onerror = () => {
        if (isClosing || generationRef.current !== gen) return;
        dispatch({
          type: 'WS_ERROR',
          generation: gen,
          reason: 'WebSocket connection error',
        });
      };
    };

    connect();

    const pingInterval = setInterval(() => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send('ping');
      }
    }, 25000);

    return () => {
      isClosing = true;
      generationRef.current += 1;
      clearInterval(pingInterval);
      if (reconnectTimeout) {
        clearTimeout(reconnectTimeout);
      }
      if (wsRef.current) {
        wsRef.current.close();
        wsRef.current = null;
      }
    };
  }, [isOpen]);

  const handleStartGame = () => {
    dispatch({ type: 'START_REQUESTED' });
    startGameMutation.mutate(
      {},
      {
        onError: (err) => {
          dispatch({
            type: 'START_FAILED',
            error: err instanceof Error ? err.message : 'Failed to start game',
          });
        },
      }
    );
  };

  const handleStopGame = () => {
    dispatch({ type: 'STOP_REQUESTED' });
    stopGameMutation.mutate(undefined, {
      onError: (err) => {
        dispatch({
          type: 'STOP_FAILED',
          error: err instanceof Error ? err.message : 'Failed to stop game',
        });
        refetchStatusRef.current();
      },
    });
  };

  const handleClearLogs = () => {
    dispatch({ type: 'CLEAR_LOGS' });
  };

  const isRunning = isRunnerRunningState(state);
  const status = state.metrics.status;
  const wsConnected = state.connection.kind === 'connected';
  const phaseMeta = state.metrics.currentPhase
    ? getPhaseMetadata(state.metrics.currentPhase)
    : null;

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="fixed inset-0 bg-black/80 flex items-center justify-center z-50 p-4"
          onClick={onClose}
          onKeyDown={(e) => e.key === 'Escape' && onClose()}
        >
          <motion.div
            initial={{ scale: 0.9, opacity: 0 }}
            animate={{ scale: 1, opacity: 1 }}
            exit={{ scale: 0.9, opacity: 0 }}
            className="bg-gray-800 rounded-xl w-full max-w-4xl max-h-[90vh] flex flex-col overflow-hidden relative"
            onClick={(e) => e.stopPropagation()}
          >
            {/* Header */}
            <div className="flex items-center justify-between p-4 border-b border-gray-700">
              <div className="flex items-center gap-3">
                <div className="text-2xl">🎮</div>
                <div>
                  <h2 className="text-xl font-bold text-white">Game Runner</h2>
                  <p className="text-sm text-gray-400">
                    {isRunning ? 'Game in progress...' : 'Start a new simulation'}
                  </p>
                </div>
              </div>

              <button
                onClick={onClose}
                className="p-2 text-gray-400 hover:text-white hover:bg-gray-700 rounded-lg transition-colors"
                aria-label="Close modal"
              >
                <svg
                  xmlns="http://www.w3.org/2000/svg"
                  width="20"
                  height="20"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                >
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>

            {/* Actionable error banner */}
            {(state.mutationError || state.metrics.error) && (
              <div
                role="alert"
                className="flex items-center justify-between gap-3 px-4 py-2 bg-red-900/40 border-b border-red-700/50 text-red-200 text-sm"
              >
                <span>{state.mutationError || state.metrics.error}</span>
                {state.mutationError && (
                  <button
                    onClick={() => dispatch({ type: 'CLEAR_ERROR' })}
                    className="text-xs underline hover:text-white"
                  >
                    Dismiss
                  </button>
                )}
              </div>
            )}

            {/* Status bar */}
            <div className="flex items-center gap-4 px-4 py-3 bg-gray-750 border-b border-gray-700">
              {/* Connection status */}
              <div className="flex items-center gap-2">
                <div
                  className={`w-2 h-2 rounded-full ${
                    wsConnected
                      ? 'bg-green-500'
                      : state.connection.kind === 'reconnecting'
                      ? 'bg-yellow-500 animate-pulse'
                      : 'bg-red-500'
                  }`}
                />
                <span className="text-xs text-gray-400">
                  {wsConnected
                    ? 'Connected'
                    : state.connection.kind === 'reconnecting'
                    ? `Reconnecting (#${state.connection.attempt})…`
                    : state.connection.kind === 'connecting'
                    ? 'Connecting…'
                    : 'Disconnected'}
                </span>
              </div>

              {isRunning && (
                <>
                  <div className="w-px h-4 bg-gray-600" />

                  {/* Day/Phase */}
                  <div className="flex items-center gap-2">
                    <span className="text-sm text-gray-300">
                      Day {state.metrics.currentDay}
                    </span>
                    {phaseMeta && (
                      <span className="text-sm text-gray-400">
                        {phaseMeta.icon} {phaseMeta.label}
                      </span>
                    )}
                  </div>

                  <div className="w-px h-4 bg-gray-600" />

                  {/* Players */}
                  {state.metrics.alivePlayers > 0 && (
                    <div className="text-sm text-gray-300">
                      👥 {state.metrics.alivePlayers} alive
                    </div>
                  )}

                  {/* Prize pot */}
                  {state.metrics.prizePot > 0 && (
                    <div className="text-sm text-yellow-400">
                      💰 £{new Intl.NumberFormat().format(state.metrics.prizePot)}
                    </div>
                  )}
                </>
              )}

              {/* Winner */}
              {state.metrics.winner && (
                <div
                  className={`text-sm font-medium ${
                    state.metrics.winner === 'FAITHFUL' ? 'text-blue-400' : 'text-red-400'
                  }`}
                >
                  🏆 {state.metrics.winner} WIN!
                </div>
              )}

              {/* Status badge */}
              <div className="ml-auto">
                <span
                  className={`px-2 py-1 rounded text-xs font-medium ${
                    status === 'running'
                      ? 'bg-green-600/20 text-green-400'
                      : status === 'starting' || status === 'stopping'
                      ? 'bg-yellow-600/20 text-yellow-400'
                      : status === 'completed'
                      ? 'bg-blue-600/20 text-blue-400'
                      : status === 'failed'
                      ? 'bg-red-600/20 text-red-400'
                      : status === 'stopped'
                      ? 'bg-yellow-600/20 text-yellow-400'
                      : 'bg-gray-600/20 text-gray-400'
                  }`}
                >
                  {status.toUpperCase()}
                </span>
              </div>
            </div>

            <CastleBroadcastPanel
              sessionId={runStatus?.game_id}
              isRunning={isRunning}
              pollWhenIdle={Boolean(runStatus?.game_id)}
            />

            {/* Log output */}
            <div
              ref={logsContainerRef}
              onScroll={handleScroll}
              className="flex-1 overflow-y-auto p-4 font-mono text-sm bg-gray-900"
            >
              {state.logs.length === 0 ? (
                <div className="flex flex-col items-center justify-center h-full text-gray-500">
                  <div className="text-4xl mb-4">📺</div>
                  <p>No logs yet. Start a game to see output.</p>
                </div>
              ) : (
                <div className="space-y-0.5">
                  {state.logs.map((log, i) => (
                    <div key={i} className="flex gap-2">
                      <span className="text-gray-600 select-none">{log.timestamp}</span>
                      <span
                        className={`flex-1 ${
                          log.text.includes('ERROR')
                            ? 'text-red-400'
                            : log.text.includes('WARNING')
                            ? 'text-yellow-400'
                            : log.text.includes('WINNER')
                            ? 'text-green-400 font-bold'
                            : log.text.includes('DAY')
                            ? 'text-blue-400 font-semibold'
                            : log.text.includes('murdered')
                            ? 'text-red-300'
                            : log.text.includes('banished')
                            ? 'text-orange-300'
                            : 'text-gray-300'
                        }`}
                      >
                        {log.text}
                      </span>
                    </div>
                  ))}
                  <div ref={logsEndRef} />
                </div>
              )}
            </div>

            {/* Auto-scroll indicator */}
            {!state.autoScroll && state.logs.length > 0 && (
              <button
                onClick={() => {
                  dispatch({ type: 'SET_AUTO_SCROLL', value: true });
                  logsEndRef.current?.scrollIntoView({ behavior: 'smooth' });
                }}
                className="absolute bottom-24 right-8 px-3 py-2 bg-blue-600 text-white text-sm rounded-lg shadow-lg hover:bg-blue-500 transition-colors"
              >
                ↓ Scroll to bottom
              </button>
            )}

            {/* Controls */}
            <div className="flex items-center gap-3 p-4 border-t border-gray-700 bg-gray-800">
              {!isRunning ? (
                <button
                  onClick={handleStartGame}
                  disabled={startGameMutation.isPending}
                  className="flex items-center gap-2 px-6 py-2.5 bg-green-600 text-white font-medium rounded-lg hover:bg-green-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                >
                  {startGameMutation.isPending ? (
                    <>
                      <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24">
                        <circle
                          className="opacity-25"
                          cx="12"
                          cy="12"
                          r="10"
                          stroke="currentColor"
                          strokeWidth="4"
                          fill="none"
                        />
                        <path
                          className="opacity-75"
                          fill="currentColor"
                          d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                        />
                      </svg>
                      Starting…
                    </>
                  ) : (
                    <>
                      <span>▶</span>
                      Start New Game
                    </>
                  )}
                </button>
              ) : (
                <button
                  onClick={handleStopGame}
                  disabled={stopGameMutation.isPending || status === 'stopping'}
                  className="flex items-center gap-2 px-6 py-2.5 bg-red-600 text-white font-medium rounded-lg hover:bg-red-500 disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                >
                  {stopGameMutation.isPending || status === 'stopping' ? (
                    <>
                      <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24">
                        <circle
                          className="opacity-25"
                          cx="12"
                          cy="12"
                          r="10"
                          stroke="currentColor"
                          strokeWidth="4"
                          fill="none"
                        />
                        <path
                          className="opacity-75"
                          fill="currentColor"
                          d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                        />
                      </svg>
                      Stopping…
                    </>
                  ) : (
                    <>
                      <span>■</span>
                      Stop Game
                    </>
                  )}
                </button>
              )}

              <button
                onClick={handleClearLogs}
                className="px-4 py-2.5 text-gray-400 hover:text-white hover:bg-gray-700 rounded-lg transition-colors"
                aria-label="Clear log output"
              >
                Clear Logs
              </button>

              <div className="ml-auto text-sm text-gray-500">
                {state.logs.length} lines
                {state.metrics.logLineCount > state.logs.length && (
                  <span> ({state.metrics.logLineCount} total)</span>
                )}
              </div>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export default GameRunner;
