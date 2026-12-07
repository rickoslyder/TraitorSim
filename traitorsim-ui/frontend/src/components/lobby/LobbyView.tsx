import { useEffect, useReducer, useRef } from 'react';
import {
  createInitialLobbyViewState,
  lobbyViewReducer,
  type LobbyData,
} from './lobbyViewReducer';
import './LobbyView.css';

interface LobbyViewProps {
  gameId: string;
  token: string;
  playerId: string;
  onGameStarted: () => void;
  onBack?: () => void;
}

export function LobbyView({
  gameId,
  token,
  playerId,
  onGameStarted,
  onBack,
}: LobbyViewProps) {
  const [state, dispatch] = useReducer(
    lobbyViewReducer,
    undefined,
    createInitialLobbyViewState
  );
  const onGameStartedRef = useRef(onGameStarted);
  useEffect(() => {
    onGameStartedRef.current = onGameStarted;
  }, [onGameStarted]);

  // Trigger parent transition once when state enters 'started'
  useEffect(() => {
    if (state.kind === 'started') {
      onGameStartedRef.current();
    }
  }, [state.kind]);

  // Generation- & AbortController-fenced lobby polling
  const generation = state.generation;
  const shouldPoll = state.kind === 'loading' || state.kind === 'ready';

  useEffect(() => {
    if (!shouldPoll) return;

    let cancelled = false;
    let activeController: AbortController | null = null;

    const fetchLobby = async () => {
      if (cancelled) return;
      activeController?.abort();
      const controller = new AbortController();
      activeController = controller;

      try {
        const response = await fetch(`/api/lobby/${gameId}`, {
          signal: controller.signal,
        });
        if (!response.ok) {
          throw new Error(`Failed to fetch lobby (HTTP ${response.status})`);
        }
        const data: LobbyData = await response.json();
        if (cancelled) return;
        dispatch({ type: 'POLL_SUCCESS', generation, lobby: data, playerId });
      } catch (err) {
        if (cancelled || (err instanceof DOMException && err.name === 'AbortError')) {
          return;
        }
        dispatch({
          type: 'POLL_FAILED',
          generation,
          message: err instanceof Error ? err.message : 'Failed to fetch lobby',
        });
      }
    };

    fetchLobby();
    const interval = setInterval(fetchLobby, 2000);
    return () => {
      cancelled = true;
      clearInterval(interval);
      activeController?.abort();
    };
  }, [gameId, playerId, generation, shouldPoll]);

  const toggleReady = async () => {
    if (state.kind !== 'ready') return;
    const nextReady = !state.isReady;
    dispatch({ type: 'ACTION_START' });
    try {
      const response = await fetch(
        `/api/lobby/${gameId}/ready?token=${encodeURIComponent(token)}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ready: nextReady }),
        }
      );

      if (!response.ok) throw new Error('Failed to update ready status');
      dispatch({ type: 'READY_UPDATED', isReady: nextReady });
    } catch (err) {
      dispatch({
        type: 'ACTION_FAILED',
        message: err instanceof Error ? err.message : 'Unknown error',
      });
    }
  };

  const startGame = async () => {
    if (state.kind !== 'ready') return;
    dispatch({ type: 'ACTION_START' });
    try {
      const response = await fetch(
        `/api/lobby/${gameId}/start?token=${encodeURIComponent(token)}`,
        {
          method: 'POST',
        }
      );

      if (!response.ok) {
        const err = await response.json().catch(() => ({ detail: 'Failed to start game' }));
        throw new Error(err.detail || 'Failed to start game');
      }

      dispatch({ type: 'START_SUCCEEDED' });
    } catch (err) {
      dispatch({
        type: 'ACTION_FAILED',
        message: err instanceof Error ? err.message : 'Unknown error',
      });
    }
  };

  if (state.kind === 'loading') {
    return (
      <div className="lobby-view loading">
        <p>Loading lobby...</p>
        {onBack && (
          <button className="back-btn" onClick={onBack}>
            ← Back to Menu
          </button>
        )}
      </div>
    );
  }

  if (state.kind === 'error') {
    return (
      <div className="lobby-view error-state" role="alert">
        <h2>Unable to Load Lobby</h2>
        <p className="error">{state.message}</p>
        <div className="lobby-actions">
          <button onClick={() => dispatch({ type: 'RESET_OR_RETRY' })}>
            Retry
          </button>
          {onBack && (
            <button className="back-btn" onClick={onBack}>
              ← Back to Menu
            </button>
          )}
        </div>
      </div>
    );
  }

  const lobby = state.lobby;
  const isHost = lobby.host_id === playerId;
  const isReady = state.kind === 'ready' ? state.isReady : true;
  const actionBusy = state.kind === 'ready' ? state.actionBusy : true;
  const actionError = state.kind === 'ready' ? state.actionError : null;
  const allReady = lobby.players.every((p) => p.ready);
  const canStart = isHost && allReady && lobby.players.length >= 4;

  return (
    <div className="lobby-view">
      <h2>{lobby.name}</h2>
      <p className="game-id">Game ID: {lobby.game_id}</p>

      <div className="lobby-config">
        <span>
          Players: {lobby.players.length}/{lobby.max_players}
        </span>
        <span>Traitors: {lobby.num_traitors}</span>
        <span>Rules: {lobby.rule_set.toUpperCase()}</span>
      </div>

      <div className="players-list">
        <h3>Players</h3>
        {lobby.players.map((player) => (
          <div
            key={player.player_id}
            className={`player-row ${player.player_id === playerId ? 'me' : ''}`}
          >
            <span className="player-name">
              {player.display_name}
              {player.is_host && <span className="host-badge">HOST</span>}
              {player.player_id === playerId && <span className="me-badge">YOU</span>}
            </span>
            <span className={`ready-status ${player.ready ? 'ready' : ''}`}>
              {player.ready ? '✓ Ready' : '⏳ Not Ready'}
            </span>
          </div>
        ))}
      </div>

      {actionError && (
        <div className="error" role="alert">
          {actionError}
        </div>
      )}

      <div className="lobby-actions">
        <button
          onClick={toggleReady}
          disabled={actionBusy}
          className={isReady ? 'ready' : ''}
        >
          {isReady ? 'Not Ready' : 'Ready Up'}
        </button>

        {isHost && (
          <button
            onClick={startGame}
            disabled={actionBusy || !canStart}
            className="start-btn"
          >
            {actionBusy ? 'Starting...' : 'Start Game'}
          </button>
        )}

        {onBack && (
          <button className="back-btn" onClick={onBack}>
            Leave Lobby
          </button>
        )}
      </div>

      {isHost && !allReady && (
        <p className="hint">All players must be ready to start</p>
      )}
    </div>
  );
}
