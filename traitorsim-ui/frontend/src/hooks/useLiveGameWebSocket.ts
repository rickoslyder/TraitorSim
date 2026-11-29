import { useEffect, useRef, useReducer, useCallback } from 'react';
import type {
  LiveGameState,
  PendingDecision,
  GameEvent,
  ChatMessage,
  PlayerAction,
} from '../types/live';
import {
  createInitialLiveGameState,
  getLiveConnectionError,
  liveGameReducer,
  MAX_RECONNECT_ATTEMPTS,
  type LiveConnectionState,
} from './liveGameReducer';

export interface UseLiveGameWebSocketReturn {
  isConnected: boolean;
  connectionState: LiveConnectionState;
  gameState: LiveGameState | null;
  pendingDecision: PendingDecision | null;
  events: GameEvent[];
  chatMessages: ChatMessage[];
  connectionError: string | null;
  actionError: string | null;
  waitingMessage: string | null;
  submitAction: (action: PlayerAction) => void;
  sendChat: (message: string, channel?: string) => void;
  clearActionError: () => void;
  reconnect: () => void;
}

export function useLiveGameWebSocket(
  gameId: string,
  explicitToken?: string | null
): UseLiveGameWebSocketReturn {
  const [state, dispatch] = useReducer(
    liveGameReducer,
    undefined,
    createInitialLiveGameState
  );
  const wsRef = useRef<WebSocket | null>(null);
  const generationRef = useRef<number>(0);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef<boolean>(true);
  const pendingDecisionRef = useRef<PendingDecision | null>(null);

  useEffect(() => {
    pendingDecisionRef.current = state.pendingDecision;
  }, [state.pendingDecision]);

  const resolveToken = useCallback((): string | null => {
    if (explicitToken) return explicitToken;
    const urlParams = new URLSearchParams(window.location.search);
    return urlParams.get('token') || sessionStorage.getItem(`game_${gameId}_token`);
  }, [explicitToken, gameId]);

  const teardownSocket = useCallback(() => {
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    if (wsRef.current) {
      const oldWs = wsRef.current;
      wsRef.current = null;
      oldWs.onopen = null;
      oldWs.onmessage = null;
      oldWs.onerror = null;
      oldWs.onclose = null;
      oldWs.close();
    }
  }, []);

  const openSocket = useCallback(
    (gen: number, token: string, attempt: number) => {
      if (!mountedRef.current || generationRef.current !== gen) return;

      let currentAttempt = attempt;
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${protocol}//${window.location.host}/ws/game/${gameId}?token=${encodeURIComponent(token)}`;
      const ws = new WebSocket(wsUrl);
      wsRef.current = ws;

      ws.onopen = () => {
        if (!mountedRef.current || generationRef.current !== gen) {
          ws.close();
          return;
        }
        currentAttempt = 0;
        dispatch({ type: 'WS_OPENED', generation: gen });
      };

      ws.onmessage = (event) => {
        if (!mountedRef.current || generationRef.current !== gen) return;
        try {
          const message = JSON.parse(event.data);

          switch (message.type) {
            case 'waiting':
              dispatch({
                type: 'MSG_WAITING',
                generation: gen,
                message: message.message || 'Waiting for game to start...',
              });
              break;

            case 'game_state':
              dispatch({
                type: 'MSG_GAME_STATE',
                generation: gen,
                gameState: message.data,
              });
              break;

            case 'decision_request':
              dispatch({
                type: 'MSG_DECISION_REQUEST',
                generation: gen,
                decision: {
                  id: message.decision_id,
                  decision_type: message.decision_type,
                  playerId: message.player_id || '',
                  timeout: message.timeout_seconds,
                  timeout_seconds: message.timeout_seconds,
                  deadline: message.deadline,
                  context: message.context || {},
                },
              });
              break;

            case 'decision_made':
            case 'action_ack':
              dispatch({
                type: 'MSG_DECISION_CLEARED',
                generation: gen,
                decisionId: message.decision_id,
              });
              break;

            case 'game_event':
              if (message.event && message.data) {
                dispatch({
                  type: 'MSG_GAME_EVENT',
                  generation: gen,
                  event: message.data,
                });
              }
              break;

            case 'chat':
              if (message.message) {
                dispatch({
                  type: 'MSG_CHAT',
                  generation: gen,
                  chat: message.message,
                });
              }
              break;

            case 'action_error':
              dispatch({
                type: 'MSG_ACTION_ERROR',
                generation: gen,
                message: message.error || message.message || 'Action could not be processed',
              });
              break;

            case 'error':
              dispatch({
                type: 'MSG_SERVER_ERROR',
                generation: gen,
                message: message.error || message.message || 'Server error',
              });
              break;
          }
        } catch (err) {
          console.error('Failed to parse message:', err);
        }
      };

      ws.onclose = (event) => {
        if (!mountedRef.current || generationRef.current !== gen) return;
        if (wsRef.current === ws) {
          wsRef.current = null;
        }
        dispatch({
          type: 'WS_CLOSED',
          generation: gen,
          code: event.code,
          reason: event.reason,
        });

        const nextAttempt = currentAttempt + 1;
        if (event.code !== 4001 && nextAttempt <= MAX_RECONNECT_ATTEMPTS) {
          const delayMs = Math.min(1000 * Math.pow(2, Math.max(0, currentAttempt - 1)), 10000);
          reconnectTimerRef.current = setTimeout(() => {
            openSocket(gen, token, nextAttempt);
          }, delayMs);
        }
      };

      ws.onerror = () => {
        if (!mountedRef.current || generationRef.current !== gen) return;
        dispatch({
          type: 'WS_ERROR',
          generation: gen,
          message: 'WebSocket connection error',
        });
      };
    },
    [gameId]
  );

  const connect = useCallback(
    (isManual = false) => {
      if (!gameId) return;
      teardownSocket();
      const gen = generationRef.current + 1;
      generationRef.current = gen;

      const token = resolveToken();
      dispatch({
        type: isManual ? 'MANUAL_RECONNECT' : 'CONNECT_START',
        hasToken: Boolean(token),
      });

      if (!token) return;
      openSocket(gen, token, 1);
    },
    [gameId, openSocket, resolveToken, teardownSocket]
  );

  useEffect(() => {
    mountedRef.current = true;
    connect(false);
    return () => {
      mountedRef.current = false;
      generationRef.current += 1;
      teardownSocket();
      dispatch({ type: 'DISCONNECT' });
    };
  }, [connect, teardownSocket]);

  const submitAction = useCallback((action: PlayerAction) => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    dispatch({ type: 'CLEAR_ACTION_ERROR' });
    const decisionId = pendingDecisionRef.current?.id;
    wsRef.current.send(
      JSON.stringify({
        type: 'action',
        data: {
          ...action,
          ...(decisionId ? { decision_id: decisionId } : {}),
        },
      })
    );
  }, []);

  const sendChat = useCallback((message: string, channel = 'public') => {
    if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return;

    wsRef.current.send(
      JSON.stringify({
        type: 'chat',
        data: { message, channel },
      })
    );
  }, []);

  const clearActionError = useCallback(() => {
    dispatch({ type: 'CLEAR_ACTION_ERROR' });
  }, []);

  const reconnect = useCallback(() => {
    connect(true);
  }, [connect]);

  return {
    isConnected: state.connection.kind === 'connected',
    connectionState: state.connection,
    gameState: state.gameState,
    pendingDecision: state.pendingDecision,
    events: state.events,
    chatMessages: state.chatMessages,
    connectionError: getLiveConnectionError(state),
    actionError: state.actionError,
    waitingMessage: state.waitingMessage,
    submitAction,
    sendChat,
    clearActionError,
    reconnect,
  };
}
