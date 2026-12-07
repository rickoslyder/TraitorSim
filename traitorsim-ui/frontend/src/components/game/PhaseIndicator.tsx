/**
 * Phase indicator component.
 * Displays current day and phase with visual styling.
 */


import {
  getPhaseMetadata,
  normalizeLifecyclePhase,
} from '../../types/canonical';

interface PhaseIndicatorProps {
  day: number;
  phase: string;
  prizePot?: number;
  aliveCount?: number;
  totalPlayers?: number;
}

export function PhaseIndicator({
  day,
  phase,
  prizePot,
  aliveCount,
  totalPlayers,
}: PhaseIndicatorProps) {
  const lifecycle = normalizeLifecyclePhase(phase);
  const config =
    lifecycle === 'ended'
      ? { icon: '🏆', color: 'text-green-400', label: 'Game Over' }
      : lifecycle === 'initialization'
      ? { icon: '⏳', color: 'text-gray-400', label: 'Preparing' }
      : (() => {
          const meta = getPhaseMetadata(lifecycle);
          return { icon: meta.icon, color: meta.textColor, label: meta.label };
        })();

  return (
    <div className="flex flex-wrap items-center gap-4 bg-gray-800 rounded-lg p-4">
      {/* Day */}
      <div className="flex items-center gap-2">
        <span className="text-2xl">📅</span>
        <div>
          <p className="text-xs text-gray-400 uppercase tracking-wide">Day</p>
          <p className="text-xl font-bold text-white">{day}</p>
        </div>
      </div>

      {/* Divider */}
      <div className="h-10 w-px bg-gray-700" />

      {/* Phase */}
      <div className="flex items-center gap-2">
        <span className="text-2xl">{config.icon}</span>
        <div>
          <p className="text-xs text-gray-400 uppercase tracking-wide">Phase</p>
          <p className={`text-xl font-bold ${config.color}`}>{config.label}</p>
        </div>
      </div>

      {/* Prize pot */}
      {prizePot !== undefined && (
        <>
          <div className="h-10 w-px bg-gray-700" />
          <div className="flex items-center gap-2">
            <span className="text-2xl">💰</span>
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wide">Prize Pot</p>
              <p className="text-xl font-bold text-green-400">
                £{new Intl.NumberFormat().format(prizePot)}
              </p>
            </div>
          </div>
        </>
      )}

      {/* Alive count */}
      {aliveCount !== undefined && totalPlayers !== undefined && (
        <>
          <div className="h-10 w-px bg-gray-700" />
          <div className="flex items-center gap-2">
            <span className="text-2xl">👥</span>
            <div>
              <p className="text-xs text-gray-400 uppercase tracking-wide">Alive</p>
              <p className="text-xl font-bold text-white">
                {aliveCount} / {totalPlayers}
              </p>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
