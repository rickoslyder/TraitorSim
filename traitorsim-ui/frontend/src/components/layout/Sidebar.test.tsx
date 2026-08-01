/**
 * Sidebar session list — automation-friendly native buttons (Playwright / a11y refs)
 * plus same-origin 3D viewer discoverability links.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, within } from '../../test/utils';
import { Sidebar } from './Sidebar';
import { useGameStore } from '../../stores/gameStore';

const mockGames = {
  games: [
    {
      id: 'game_20260104_012251',
      name: 'Game 2026-01-04 01:22',
      total_days: 11,
      winner: 'FAITHFUL',
    },
    {
      id: 'game_in_progress_9',
      name: 'Game In Progress',
      total_days: 3,
      winner: 'UNKNOWN',
    },
    {
      id: 'bad/id',
      name: 'Bad Id Session',
      total_days: 1,
      winner: 'TRAITORS',
    },
  ],
  total: 3,
  reports_dir: '/data',
};

vi.mock('../runner/GameRunner', () => ({
  GameRunner: () => null,
}));

vi.mock('../../api/hooks', () => ({
  useGames: () => ({
    data: mockGames,
    isLoading: false,
    error: null,
    refetch: vi.fn(),
  }),
  usePrefetchGame: () => vi.fn(),
  useRunStatus: () => ({ data: { running: false } }),
}));

describe('Sidebar game sessions', () => {
  beforeEach(() => {
    useGameStore.setState({
      selectedGameId: null,
      sidebarOpen: true,
    });
  });

  it('exposes data-testid per session and selects on click', () => {
    render(<Sidebar />);

    const btn = screen.getByTestId('game-session-game_20260104_012251');
    expect(btn).toHaveAttribute('type', 'button');
    expect(btn).toHaveAttribute('aria-label', 'Select game: Game 2026-01-04 01:22');

    fireEvent.click(btn);

    expect(useGameStore.getState().selectedGameId).toBe('game_20260104_012251');
    expect(btn).toHaveAttribute('aria-pressed', 'true');
  });

  it('adds Replay in 3D link for completed sessions with target/rel', () => {
    render(<Sidebar />);

    const link = screen.getByRole('link', {
      name: 'Replay in 3D: Game 2026-01-04 01:22',
    });
    expect(link).toHaveAttribute(
      'href',
      '/3d/?session=game_20260104_012251&replay=1',
    );
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('labels in-progress historical items Watch in 3D without replay=1', () => {
    render(<Sidebar />);

    const link = screen.getByRole('link', {
      name: 'Watch in 3D: Game In Progress',
    });
    expect(link).toHaveAttribute('href', '/3d/?session=game_in_progress_9');
    expect(link.getAttribute('href')).not.toContain('replay=');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('does not render 3D link for invalid session ids', () => {
    render(<Sidebar />);

    const selectBtn = screen.getByTestId('game-session-bad/id');
    expect(selectBtn).toBeInTheDocument();
    expect(
      screen.queryByRole('link', { name: /Bad Id Session/i }),
    ).not.toBeInTheDocument();
  });

  it('keeps selection working when 3D link is present (no nested buttons)', () => {
    const { container } = render(<Sidebar />);

    expect(container.querySelector('button button')).toBeNull();
    expect(container.querySelector('button a')).toBeNull();
    expect(container.querySelector('a button')).toBeNull();

    const row = screen.getByTestId('game-session-game_20260104_012251').closest(
      '[data-testid="game-session-row-game_20260104_012251"]',
    );
    expect(row).toBeTruthy();

    const selectBtn = within(row as HTMLElement).getByTestId(
      'game-session-game_20260104_012251',
    );
    fireEvent.click(selectBtn);
    expect(useGameStore.getState().selectedGameId).toBe('game_20260104_012251');

    // Clicking the 3D link must not select via nested control; selection stays from button
    const link = within(row as HTMLElement).getByRole('link', {
      name: /Replay in 3D/,
    });
    fireEvent.click(link);
    expect(useGameStore.getState().selectedGameId).toBe('game_20260104_012251');
  });
});
