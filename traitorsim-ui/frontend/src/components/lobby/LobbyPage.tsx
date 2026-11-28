import { useState } from 'react';
import { LobbyCreator } from './LobbyCreator';
import { LobbyJoiner } from './LobbyJoiner';
import { LobbyView } from './LobbyView';
import { LiveGameView } from '../game/LiveGameView';
import './LobbyPage.css';

type LobbyRoute =
  | { view: 'menu' }
  | { view: 'create' }
  | { view: 'join' }
  | { view: 'lobby'; gameId: string; token: string; playerId: string }
  | { view: 'game'; gameId: string; token: string; playerId: string };

export function LobbyPage() {
  const [route, setRoute] = useState<LobbyRoute>({ view: 'menu' });

  const enterLobby = (gameId: string, token: string, playerId: string) => {
    try {
      sessionStorage.setItem(`game_${gameId}_token`, token);
    } catch {
      // sessionStorage may be unavailable in strict privacy modes; token is also passed via prop
    }
    setRoute({ view: 'lobby', gameId, token, playerId });
  };

  const handleGameStarted = () => {
    setRoute((prev) =>
      prev.view === 'lobby'
        ? { view: 'game', gameId: prev.gameId, token: prev.token, playerId: prev.playerId }
        : prev
    );
  };

  const handleReturnToMenu = () => {
    setRoute({ view: 'menu' });
  };

  return (
    <div className="lobby-page">
      {route.view === 'menu' && (
        <div className="lobby-menu">
          <h1>TraitorSim</h1>
          <p className="tagline">The Traitors - Play with Friends</p>
          <div className="menu-buttons">
            <button onClick={() => setRoute({ view: 'create' })} className="primary">
              Create Game
            </button>
            <button onClick={() => setRoute({ view: 'join' })}>
              Join Game
            </button>
          </div>
        </div>
      )}

      {route.view === 'create' && (
        <>
          <button className="back-btn" onClick={handleReturnToMenu}>
            ← Back
          </button>
          <LobbyCreator onLobbyCreated={enterLobby} />
        </>
      )}

      {route.view === 'join' && (
        <>
          <button className="back-btn" onClick={handleReturnToMenu}>
            ← Back
          </button>
          <LobbyJoiner onJoined={enterLobby} />
        </>
      )}

      {route.view === 'lobby' && (
        <LobbyView
          gameId={route.gameId}
          token={route.token}
          playerId={route.playerId}
          onGameStarted={handleGameStarted}
          onBack={handleReturnToMenu}
        />
      )}

      {route.view === 'game' && (
        <LiveGameView
          gameId={route.gameId}
          token={route.token}
          onLeave={handleReturnToMenu}
        />
      )}
    </div>
  );
}
