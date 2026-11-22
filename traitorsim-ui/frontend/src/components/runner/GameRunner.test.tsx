/**
 * GameRunner 3D discoverability — Watch Live / View in 3D link.
 */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen } from '../../test/utils';
import { GameRunner } from './GameRunner';

const useRunStatus = vi.fn();
const mutateStart = vi.fn();
const mutateStop = vi.fn();
const mutateSync = vi.fn();

vi.mock('../../api/hooks', () => ({
  useRunStatus: () => useRunStatus(),
  useStartGame: () => ({ mutate: mutateStart, isPending: false }),
  useStopGame: () => ({ mutate: mutateStop, isPending: false }),
  useSyncGames: () => ({ mutate: mutateSync }),
  useWorldProjection: () => ({ data: null, isLoading: false, isError: false }),
}));

class MockWebSocket {
  static OPEN = 1;
  readyState = MockWebSocket.OPEN;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  send = vi.fn();
  close = vi.fn();
  // Intentionally do not fire onopen — avoids act() noise; link tests are sync.
  constructor(_url: string) {}
}

describe('GameRunner 3D viewer link', () => {
  const OriginalWebSocket = globalThis.WebSocket;

  beforeEach(() => {
    vi.clearAllMocks();
    // @ts-expect-error test stub
    globalThis.WebSocket = MockWebSocket;
  });

  afterEach(() => {
    globalThis.WebSocket = OriginalWebSocket;
  });

  it('shows Watch Live in 3D with valid href while running', () => {
    useRunStatus.mockReturnValue({
      data: {
        running: true,
        game_id: 'game_live_001',
        status: 'running',
        current_day: 2,
        current_phase: 'mission',
        alive_players: 10,
        prize_pot: 1000,
        log_line_count: 0,
      },
      refetch: vi.fn(),
    });

    render(<GameRunner isOpen onClose={() => {}} />);

    const link = screen.getByRole('link', { name: 'Watch Live in 3D' });
    expect(link).toHaveAttribute('href', '/3d/?session=game_live_001');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(screen.queryByRole('link', { name: 'Replay in 3D' })).not.toBeInTheDocument();
  });

  it('shows Replay in 3D when not running but game_id is present', () => {
    useRunStatus.mockReturnValue({
      data: {
        running: false,
        game_id: 'game_done_002',
        status: 'completed',
        current_day: 11,
        current_phase: 'ended',
        alive_players: 3,
        prize_pot: 5000,
        winner: 'FAITHFUL',
        log_line_count: 10,
      },
      refetch: vi.fn(),
    });

    render(<GameRunner isOpen onClose={() => {}} />);

    const link = screen.getByRole('link', { name: 'Replay in 3D' });
    expect(link).toHaveAttribute('href', '/3d/?session=game_done_002&replay=1');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('does not render 3D link for invalid game_id', () => {
    useRunStatus.mockReturnValue({
      data: {
        running: true,
        game_id: '../evil',
        status: 'running',
        current_day: 1,
        current_phase: 'breakfast',
        alive_players: 12,
        prize_pot: 0,
        log_line_count: 0,
      },
      refetch: vi.fn(),
    });

    render(<GameRunner isOpen onClose={() => {}} />);

    expect(screen.queryByRole('link', { name: /3D/i })).not.toBeInTheDocument();
  });

  it('does not render 3D link when game_id is missing', () => {
    useRunStatus.mockReturnValue({
      data: {
        running: false,
        status: 'idle',
        current_day: 0,
        current_phase: '',
        alive_players: 0,
        prize_pot: 0,
        log_line_count: 0,
      },
      refetch: vi.fn(),
    });

    render(<GameRunner isOpen onClose={() => {}} />);

    expect(screen.queryByRole('link', { name: /3D/i })).not.toBeInTheDocument();
  });
});
