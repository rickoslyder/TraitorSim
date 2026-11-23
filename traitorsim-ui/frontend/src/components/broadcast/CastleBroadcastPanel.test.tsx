/**
 * Castle broadcast panel — UE projection operator affordance.
 */

import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '../../test/utils';
import { CastleBroadcastPanel } from './CastleBroadcastPanel';
import { useWorldProjection } from '../../api/hooks';

vi.mock('../../api/hooks', () => ({
  useWorldProjection: vi.fn(),
}));

const mockUseWorldProjection = vi.mocked(useWorldProjection);

function projectionQuery(value: unknown) {
  return value as ReturnType<typeof useWorldProjection>;
}

describe('CastleBroadcastPanel', () => {
  beforeEach(() => {
    mockUseWorldProjection.mockReset();
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({ data: null, isLoading: false, isError: false })
    );
  });

  it('renders an operator prompt before a session exists', () => {
    render(<CastleBroadcastPanel />);

    expect(screen.getByTestId('castle-broadcast-empty')).toBeInTheDocument();
    expect(screen.getByText(/Start a run/i)).toBeInTheDocument();
    expect(mockUseWorldProjection).toHaveBeenCalledWith(undefined, false);
  });

  it('shows the session id and UE polling URL when a session exists', () => {
    render(<CastleBroadcastPanel sessionId="game_20260712_010203" isRunning />);

    expect(screen.getByTestId('castle-broadcast-panel')).toBeInTheDocument();
    expect(screen.getByText('game_20260712_010203')).toBeInTheDocument();
    expect(
      screen.getByText(
        'https://traitorsim.rbnk.uk/api/sessions/game_20260712_010203/projection/world'
      )
    ).toBeInTheDocument();
    expect(mockUseWorldProjection).toHaveBeenCalledWith('game_20260712_010203', true);
  });

  it('distinguishes a missing snapshot from a request failure', () => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({ data: null, isLoading: false, isError: false })
    );

    render(<CastleBroadcastPanel sessionId="game_waiting" isRunning />);

    expect(screen.getByText('Waiting for projection snapshot/report…')).toBeInTheDocument();
    expect(screen.queryByText('Projection request failed.')).not.toBeInTheDocument();
  });

  it('renders a compact world projection summary', () => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({
        data: {
          schema_version: 'v1',
          session_id: 'game_live',
          day: 3,
          phase: 'round_table',
          location_id: 'round_table',
          prize_pot: 47280.49,
          alive_count: 2,
          players: [
            {
              id: 'player_00',
              display_name: 'Rae Sinclair',
              alive: true,
              seat_index: 0,
              role_visible: 'traitor',
            },
            {
              id: 'player_01',
              display_name: 'Gemma Ashworth-Clarke',
              alive: true,
              seat_index: 1,
              role_visible: 'faithful',
            },
          ],
        },
        isLoading: false,
        isError: false,
      })
    );

    render(<CastleBroadcastPanel sessionId="game_live" isRunning />);

    expect(screen.getByText(/Phase/)).toBeInTheDocument();
    expect(screen.getAllByText(/round_table/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/47,280/)).toBeInTheDocument();
    expect(screen.getByText(/Alive/)).toBeInTheDocument();
    expect(screen.getByText(/Rae Sinclair/)).toBeInTheDocument();
    expect(screen.getByText(/Gemma Ashworth-Clarke/)).toBeInTheDocument();
    expect(screen.queryByTestId('castle-broadcast-charity')).not.toBeInTheDocument();
  });

  it('labels a charity prize pot as for charity', () => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({
        data: {
          schema_version: 'v1',
          session_id: 'game_charity',
          day: 9,
          phase: 'final_firepit',
          location_id: 'firepit',
          prize_pot: 83000,
          alive_count: 0,
          players: [],
          ruleset_prize_beneficiary: 'charity',
        },
        isLoading: false,
        isError: false,
      })
    );

    render(<CastleBroadcastPanel sessionId="game_charity" isRunning />);

    expect(screen.getByTestId('castle-broadcast-charity')).toHaveTextContent('for charity');
  });

  it.each([
    [undefined, '£47,280'],
    [null, '£47,280'],
    ['GBP', '£47,280'],
    ['EUR', '€47,280'],
    ['USD', '$47,280'],
  ])('renders the pot in the ruleset currency %s', (currency, expected) => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({
        data: {
          schema_version: 'v1',
          session_id: 'game_currency',
          day: 2,
          phase: 'mission',
          location_id: 'mission',
          prize_pot: 47280,
          alive_count: 0,
          players: [],
          ruleset_currency: currency,
        },
        isLoading: false,
        isError: false,
      })
    );

    render(<CastleBroadcastPanel sessionId="game_currency" isRunning />);

    expect(screen.getByTestId('castle-broadcast-pot')).toHaveTextContent(expected);
  });

  it('shows season staging and one fire station per finalist', () => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({
        data: {
          schema_version: 'v1',
          session_id: 'game_fire',
          day: 12,
          phase: 'final_firepit',
          location_id: 'round_table',
          prize_pot: 50000,
          alive_count: 3,
          players: [],
          ruleset_currency: 'EUR',
          world: {
            ruleset_id: 'ie_s2',
            location_name: 'Slane Castle',
            rooms: [],
            fire: {
              layout_id: 'manor_brazier_arc',
              participant_mode: 'standing',
              site: 'a brazier in front of the castle',
              host_position: 'presentation_axis',
              stations: [
                { index: 0, x: 0.94, y: 0.342, facing_deg: 200 },
                { index: 1, x: 0, y: 1, facing_deg: 270 },
                { index: 2, x: -0.94, y: 0.342, facing_deg: 340 },
              ],
            },
          },
        },
        isLoading: false,
        isError: false,
      })
    );

    render(<CastleBroadcastPanel sessionId="game_fire" isRunning />);

    expect(screen.getByTestId('castle-broadcast-world')).toHaveTextContent('Slane Castle');
    expect(screen.getByTestId('castle-broadcast-world')).toHaveTextContent('manor_brazier_arc');
    expect(screen.getByTestId('castle-broadcast-fire-stations')).toHaveTextContent('3 stations');
  });

  it('omits staging for older projections without a world block', () => {
    mockUseWorldProjection.mockReturnValue(
      projectionQuery({
        data: {
          schema_version: 'v1',
          session_id: 'game_old',
          day: 1,
          phase: 'breakfast',
          location_id: 'breakfast_hall',
          prize_pot: 0,
          alive_count: 0,
          players: [],
        },
        isLoading: false,
        isError: false,
      })
    );

    render(<CastleBroadcastPanel sessionId="game_old" isRunning />);

    expect(screen.queryByTestId('castle-broadcast-world')).not.toBeInTheDocument();
  });
});
