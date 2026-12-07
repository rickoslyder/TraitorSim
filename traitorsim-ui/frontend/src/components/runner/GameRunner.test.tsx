import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, act, fireEvent } from '@testing-library/react';
import { GameRunner } from './GameRunner';

const refetchMock = vi.fn();
const startMutateMock = vi.fn();
const stopMutateMock = vi.fn();
const syncMutateMock = vi.fn();

interface MockRunStatus {
  running: boolean;
  game_id?: string;
  status?: string;
  current_day: number;
  current_phase: string;
  alive_players: number;
  prize_pot: number;
  winner?: string;
  started_at?: string;
  log_line_count: number;
}

let mockRunStatusData: MockRunStatus | undefined;

vi.mock('../../api/hooks', () => ({
  useRunStatus: () => ({
    data: mockRunStatusData,
    refetch: refetchMock,
  }),
  useStartGame: () => ({
    mutate: startMutateMock,
    isPending: false,
  }),
  useStopGame: () => ({
    mutate: stopMutateMock,
    isPending: false,
  }),
  useSyncGames: () => ({
    mutate: syncMutateMock,
    isPending: false,
  }),
  useWorldProjection: () => ({
    data: null,
    isLoading: false,
    isError: false,
  }),
}));

vi.mock('framer-motion', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: {
    div: ({
      children,
      className,
      onClick,
      onKeyDown,
    }: React.HTMLAttributes<HTMLDivElement>) => (
      <div className={className} onClick={onClick} onKeyDown={onKeyDown}>
        {children}
      </div>
    ),
  },
}));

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

  triggerMessage(data: string): void {
    this.onmessage?.(new MessageEvent('message', { data }));
  }
}

describe('GameRunner component lifecycle & generation sync', () => {
  const originalWebSocket = globalThis.WebSocket;
  const originalScrollIntoView = Element.prototype.scrollIntoView;

  beforeEach(() => {
    MockWebSocket.instances = [];
    mockRunStatusData = undefined;
    refetchMock.mockReset();
    startMutateMock.mockReset();
    stopMutateMock.mockReset();
    syncMutateMock.mockReset();
    Element.prototype.scrollIntoView = vi.fn();
    Object.defineProperty(globalThis, 'WebSocket', {
      writable: true,
      configurable: true,
      value: MockWebSocket,
    });
  });

  afterEach(() => {
    Object.defineProperty(globalThis, 'WebSocket', {
      writable: true,
      configurable: true,
      value: originalWebSocket,
    });
    Element.prototype.scrollIntoView = originalScrollIntoView;
    vi.restoreAllMocks();
  });

  it('keeps generation synchronized in React.StrictMode and handles plain-text pong cleanly', () => {
    const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});

    render(
      <React.StrictMode>
        <GameRunner isOpen={true} onClose={vi.fn()} />
      </React.StrictMode>
    );

    // StrictMode mounts, runs cleanup (bumping generationRef), and remounts
    expect(MockWebSocket.instances.length).toBeGreaterThanOrEqual(2);
    const activeWs = MockWebSocket.instances[MockWebSocket.instances.length - 1];

    act(() => {
      activeWs.triggerOpen();
    });
    expect(screen.getByText('Connected')).toBeInTheDocument();

    // Plain-text pong must not trigger JSON.parse SyntaxError
    act(() => {
      activeWs.triggerMessage('pong');
    });
    expect(errorSpy).not.toHaveBeenCalled();

    // Live WebSocket log & status messages must be accepted (not dropped by generation desync)
    act(() => {
      activeWs.triggerMessage(
        JSON.stringify({
          type: 'log',
          data: { line: 'DAY 1 StrictMode event received' },
        })
      );
      activeWs.triggerMessage(
        JSON.stringify({
          type: 'status',
          data: { id: 'g_strict', status: 'running', generation: 1, current_day: 2 },
        })
      );
    });

    expect(screen.getByText('DAY 1 StrictMode event received')).toBeInTheDocument();
    expect(screen.getByText('Day 2')).toBeInTheDocument();
  });

  it('does not desync generation across modal close and reopen', () => {
    const onClose = vi.fn();
    const { rerender } = render(<GameRunner isOpen={true} onClose={onClose} />);
    const ws1 = MockWebSocket.instances[MockWebSocket.instances.length - 1];

    act(() => {
      ws1.triggerOpen();
    });
    expect(screen.getByText('Connected')).toBeInTheDocument();

    // Close modal then reopen modal
    rerender(<GameRunner isOpen={false} onClose={onClose} />);
    rerender(<GameRunner isOpen={true} onClose={onClose} />);

    const ws2 = MockWebSocket.instances[MockWebSocket.instances.length - 1];
    expect(ws2).not.toBe(ws1);

    act(() => {
      ws2.triggerOpen();
      ws2.triggerMessage(
        JSON.stringify({ type: 'log', data: { line: 'Reopened modal live log' } })
      );
      // Stale message on old socket must be dropped
      ws1.triggerMessage(
        JSON.stringify({ type: 'log', data: { line: 'Stale closed socket log' } })
      );
    });

    expect(screen.getByText('Connected')).toBeInTheDocument();
    expect(screen.getByText('Reopened modal live log')).toBeInTheDocument();
    expect(screen.queryByText('Stale closed socket log')).not.toBeInTheDocument();
  });

  it('reverts status from stopping and triggers status refetch when stop mutation fails', () => {
    mockRunStatusData = {
      running: true,
      game_id: 'g_stop_fail',
      status: 'running',
      current_day: 1,
      current_phase: 'mission',
      alive_players: 10,
      prize_pot: 5000,
      log_line_count: 1,
    };

    stopMutateMock.mockImplementation(
      (_arg: undefined, options?: { onError?: (err: Error) => void }) => {
        options?.onError?.(new Error('Stop request failed'));
      }
    );

    render(<GameRunner isOpen={true} onClose={vi.fn()} />);
    const stopButton = screen.getByRole('button', { name: /Stop Game/i });
    expect(stopButton).not.toBeDisabled();

    fireEvent.click(stopButton);

    expect(screen.getByRole('alert')).toHaveTextContent('Stop request failed');
    expect(screen.getByText('RUNNING')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Stop Game/i })).not.toBeDisabled();
    expect(refetchMock).toHaveBeenCalledTimes(1);
  });
});
