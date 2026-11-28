---------------------- MODULE WebSocketHubReconnect ----------------------
\* Models: traitorsim-ui/backend/app/websocket/hub.py, traitorsim-ui/backend/app/routers/websocket.py, traitorsim-ui/frontend/src/hooks/liveGameReducer.ts, traitorsim-ui/frontend/src/hooks/useLiveGameWebSocket.ts
\*
\* Formally verifies generation-fenced WebSocket reconnect/disconnect protocol
\* across backend WebSocketHub and frontend liveGameReducer:
\*   - Player reconnects with a new socket while prior socket handler's
\*     finally: disconnect() has not yet run on the backend.
\*   - Client reconnects while prior browser WebSocket's async onclose event
\*     fires out-of-order.
\*
\* FIXED_MODE = TRUE  enforces connection identity/generation checks in both
\*                    hub.disconnect(connection=...) and liveGameReducer.
\* FIXED_MODE = FALSE reproduces the pre-hardening eviction & clobber races.

EXTENDS Naturals

CONSTANTS
    MAX_GEN,     \* Maximum reconnect generations explored (e.g. 3)
    FIXED_MODE   \* TRUE for hardened implementation, FALSE for buggy baseline

VARIABLES
    hubGen,         \* Active generation registered in WebSocketHub (0 = disconnected)
    clientGen,      \* Current client connection generation (0 = none)
    clientStatus,   \* Client reducer state: idle | connecting | connected | reconnecting
    socketState,    \* Per-gen socket state: unused | open | closed
    pendingHubClean,\* Set of older server handlers awaiting finally: hub.disconnect()
    pendingCliClose \* Set of closed sockets whose async browser onclose has not fired

vars == <<hubGen, clientGen, clientStatus, socketState, pendingHubClean, pendingCliClose>>

Gens == 1..MAX_GEN

TypeOK ==
    /\ hubGen \in 0..MAX_GEN
    /\ clientGen \in 0..MAX_GEN
    /\ clientStatus \in {"idle", "connecting", "connected", "reconnecting"}
    /\ socketState \in [Gens -> {"unused", "open", "closed"}]
    /\ pendingHubClean \subseteq Gens
    /\ pendingCliClose \subseteq Gens

Init ==
    /\ hubGen = 0
    /\ clientGen = 0
    /\ clientStatus = "idle"
    /\ socketState = [g \in Gens |-> "unused"]
    /\ pendingHubClean = {}
    /\ pendingCliClose = {}

\* Client opens a new WebSocket connection (initial or reconnect)
ClientConnect ==
    /\ clientGen < MAX_GEN
    /\ LET nextG == clientGen + 1
           prevG == clientGen
       IN
       /\ clientGen' = nextG
       /\ hubGen' = nextG
       /\ clientStatus' = "connecting"
       /\ socketState' = IF prevG > 0
                         THEN [socketState EXCEPT ![prevG] = "closed", ![nextG] = "open"]
                         ELSE [socketState EXCEPT ![nextG] = "open"]
       /\ pendingHubClean' = IF prevG > 0 /\ socketState[prevG] = "open"
                             THEN pendingHubClean \cup {prevG}
                             ELSE pendingHubClean
       /\ pendingCliClose' = IF prevG > 0 /\ socketState[prevG] = "open"
                             THEN pendingCliClose \cup {prevG}
                             ELSE pendingCliClose

\* Browser WebSocket fires onopen for generation g
ClientOnOpen(g) ==
    /\ socketState[g] = "open"
    /\ IF FIXED_MODE
       THEN /\ g = clientGen
            /\ clientStatus' = "connected"
       ELSE /\ clientStatus' = "connected"
    /\ UNCHANGED <<hubGen, clientGen, socketState, pendingHubClean, pendingCliClose>>

\* Network drops the currently open socket g (schedules both server finally & client onclose)
NetworkDrop(g) ==
    /\ socketState[g] = "open"
    /\ socketState' = [socketState EXCEPT ![g] = "closed"]
    /\ pendingHubClean' = pendingHubClean \cup {g}
    /\ pendingCliClose' = pendingCliClose \cup {g}
    /\ UNCHANGED <<hubGen, clientGen, clientStatus>>

\* Backend websocket handler finally: hub.disconnect(...) runs for generation g
ServerFinallyDisconnect(g) ==
    /\ g \in pendingHubClean
    /\ pendingHubClean' = pendingHubClean \ {g}
    /\ IF FIXED_MODE
       THEN \* Generation-fenced: only unregister if g is still the active socket
            hubGen' = IF hubGen = g THEN 0 ELSE hubGen
       ELSE \* BUGGY baseline: unconditionally deletes player's connection entry
            hubGen' = 0
    /\ UNCHANGED <<clientGen, clientStatus, socketState, pendingCliClose>>

\* Frontend WebSocket async onclose callback fires for generation g
ClientOnClose(g) ==
    /\ g \in pendingCliClose
    /\ pendingCliClose' = pendingCliClose \ {g}
    /\ IF FIXED_MODE
       THEN \* Generation-fenced: ignore close events from superseded generations
            clientStatus' = IF g = clientGen THEN "reconnecting" ELSE clientStatus
       ELSE \* BUGGY baseline: unconditionally marks client disconnected/reconnecting
            clientStatus' = "reconnecting"
    /\ UNCHANGED <<hubGen, clientGen, socketState, pendingHubClean>>

\* Stutter once max generation is reached and all pending cleanups have drained
DoneStutter ==
    /\ clientGen = MAX_GEN
    /\ pendingHubClean = {}
    /\ pendingCliClose = {}
    /\ UNCHANGED vars

Next ==
    \/ ClientConnect
    \/ \E g \in Gens : ClientOnOpen(g)
    \/ \E g \in Gens : NetworkDrop(g)
    \/ \E g \in Gens : ServerFinallyDisconnect(g)
    \/ \E g \in Gens : ClientOnClose(g)
    \/ DoneStutter

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

\* An open latest socket must NEVER be evicted from WebSocketHub by a stale disconnect.
ActiveOpenSocketRegistered ==
    (clientGen > 0 /\ socketState[clientGen] = "open") => hubGen = clientGen

\* A client reporting "connected" must have its current socket open and registered.
\* (Note: a network drop transitions socketState to "closed" transiently before
\*  ClientOnClose runs, so we specifically check that while the current socket IS
\*  open and already opened, a stale onclose cannot falsely mark it "reconnecting".)
NoStaleClobberWhileActiveOpen ==
    (clientGen > 0 /\ socketState[clientGen] = "open") =>
        (clientStatus \in {"connecting", "connected"})

SafetyInvariant ==
    /\ TypeOK
    /\ ActiveOpenSocketRegistered
    /\ NoStaleClobberWhileActiveOpen

=============================================================================
