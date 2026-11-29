import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, renderHook, screen, act, fireEvent } from '@testing-library/react';
import { useLiveGameWebSocket } from './useLiveGameWebSocket';
import { MAX_RECONNECT_ATTEMPTS } from './liveGameReducer';
import { LiveGameView } from '../components/game/LiveGameView';

class MockWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;
  static instances: MockWebSocket[] = [];

  readonly url: string;
  readyState: number = MockWebSocket.CONNECTING;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  send = vi.fn();
  close = vi.fn(() => {
    this.readyState = MockWebSocket.CLOSED;
  });

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  triggerOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  triggerMessage(payload: unknown): void {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(payload) }));
  }

  triggerClose(code = 1006, reason = ''): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.(new CloseEvent('close', { code, reason }));
  }
}

describe('useLiveGameWebSocket & LiveGameView reconnect and action_error behavior', () => {
  const originalWebSocket = globalThis.WebSocket;
  const originalScrollIntoView = Element.prototype.scrollIntoView;

  beforeEach(() => {
    MockWebSocket.instances = [];
    Element.prototype.scrollIntoView = vi.fn();
    Object.defineProperty(globalThis, 'WebSocket', {
      writable: true,
      configurable: true,
      value: MockWebSocket,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(globalThis, 'WebSocket', {
      writable: true,
      configurable: true,
      value: originalWebSocket,
    });
    Element.prototype.scrollIntoView = originalScrollIntoView;
    vi.restoreAllMocks();
  });

  it('resets reconnect attempt counter on ws.onopen so future drops get full retry budget', () => {
    vi.useFakeTimers();
    const { result } = renderHook(() => useLiveGameWebSocket('game-retry', 'token-abc'));
    expect(MockWebSocket.instances).toHaveLength(1);

    // Fail the first (MAX_RECONNECT_ATTEMPTS - 1) attempts before opening
    for (let i = 0; i < MAX_RECONNECT_ATTEMPTS - 1; i++) {
      const ws = MockWebSocket.instances[MockWebSocket.instances.length - 1];
      act(() => {
        ws.triggerClose(1006, 'transient drop');
      });
      act(() => {
        vi.advanceTimersByTime(15000);
      });
    }

    // Attempt #5 succeeds
    expect(MockWebSocket.instances).toHaveLength(MAX_RECONNECT_ATTEMPTS);
    const openWs = MockWebSocket.instances[MockWebSocket.instances.length - 1];
    act(() => {
      openWs.triggerOpen();
    });
    expect(result.current.isConnected).toBe(true);

    // Now drop AFTER opening: attempt counter must have reset to 0 on open, so nextAttempt = 1
    act(() => {
      openWs.triggerClose(1006, 'mid-game drop');
    });
    expect(result.current.connectionState.kind).toBe('reconnecting');
    if (result.current.connectionState.kind === 'reconnecting') {
      expect(result.current.connectionState.attempt).toBe(1);
    }

    // Timer must schedule a fresh reconnect socket!
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(MockWebSocket.instances).toHaveLength(MAX_RECONNECT_ATTEMPTS + 1);
  });

  it('keeps ActionPanel and ChatPanel enabled on recoverable action_error and clears on new action', () => {
    render(<LiveGameView gameId="game-live" token="token-live" />);
    const ws = MockWebSocket.instances[MockWebSocket.instances.length - 1];

    act(() => {
      ws.triggerOpen();
      ws.triggerMessage({
        type: 'game_state',
        data: {
          gameId: 'game-live',
          day: 2,
          phase: 'roundtable',
          prizePot: 12000,
          prize_pot: 12000,
          alive_count: 2,
          status: 'in_progress',
          my_player_id: 'p1',
          my_role: 'FAITHFUL',
          my_alive: true,
          fellow_traitors: [],
          players: [
            { id: 'p1', name: 'Alice', alive: true, isAlive: true },
            { id: 'p2', name: 'Bob', alive: true, isAlive: true },
          ],
        },
      });
      ws.triggerMessage({
        type: 'decision_request',
        decision_id: 'dec-42',
        decision_type: 'vote',
        player_id: 'p1',
        timeout_seconds: 60,
        deadline: new Date(Date.now() + 60000).toISOString(),
        context: {
          available_targets: [
            { id: 'p2', name: 'Bob', alive: true, isAlive: true },
          ],
        },
      });
    });

    // Server replies with recoverable action_error
    act(() => {
      ws.triggerMessage({
        type: 'action_error',
        error: 'Failed to process action',
      });
    });

    // Error is shown in dismissible banner, NOT disconnection banner
    expect(screen.getByRole('alert')).toHaveTextContent('Failed to process action');
    expect(screen.queryByText(/Disconnected from game/i)).not.toBeInTheDocument();

    // Chat input and voting panel remain ENABLED (isConnected is still true)
    const chatInput = screen.getByPlaceholderText('Type a message…');
    expect(chatInput).not.toBeDisabled();

    const voteBobBtn = screen.getByRole('button', { name: /Bob/i });
    expect(voteBobBtn).not.toBeDisabled();

    // Dismissing clears banner
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss' }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();

    // Re-trigger action_error and verify submitting an action clears it automatically
    act(() => {
      ws.triggerMessage({
        type: 'action_error',
        error: 'Try again',
      });
    });
    expect(screen.getByRole('alert')).toHaveTextContent('Try again');

    fireEvent.click(voteBobBtn);
    const confirmBtn = screen.getByRole('button', { name: 'Confirm Vote' });
    fireEvent.click(confirmBtn);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
