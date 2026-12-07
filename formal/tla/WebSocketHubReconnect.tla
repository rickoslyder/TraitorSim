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
    socketState,    \* Per-gen socket state: unused | dialing | aborted | open | closed
    pendingHubClean,\* Set of older server handlers awaiting finally: hub.disconnect()
    pendingCliClose \* Set of closed sockets whose async browser onclose has not fired

vars == <<hubGen, clientGen, clientStatus, socketState, pendingHubClean, pendingCliClose>>

Gens == 1..MAX_GEN

TypeOK ==
    /\ hubGen \in 0..MAX_GEN
    /\ clientGen \in 0..MAX_GEN
    /\ clientStatus \in {"idle", "connecting", "connected", "reconnecting"}
    /\ socketState \in [Gens -> {"unused", "dialing", "aborted", "open", "closed"}]
    /\ pendingHubClean \subseteq Gens
    /\ pendingCliClose \subseteq Gens

Init ==
    /\ hubGen = 0
    /\ clientGen = 0
    /\ clientStatus = "idle"
    /\ socketState = [g \in Gens |-> "unused"]
    /\ pendingHubClean = {}
    /\ pendingCliClose = {}

\* Client initiates a new WebSocket handshake (initial or reconnect) asynchronously.
\* Note: hubGen is NOT updated here — the server accepts asynchronously via ServerAccept(g).
ClientConnect ==
    /\ clientGen < MAX_GEN
    /\ LET nextG == clientGen + 1
           prevG == clientGen
       IN
       /\ clientGen' = nextG
       /\ clientStatus' = "connecting"
       /\ socketState' =
            IF prevG > 0 /\ socketState[prevG] = "open"
            THEN [socketState EXCEPT ![prevG] = "closed", ![nextG] = "dialing"]
            ELSE IF prevG > 0 /\ socketState[prevG] = "dialing"
                 THEN [socketState EXCEPT ![prevG] = "aborted", ![nextG] = "dialing"]
                 ELSE [socketState EXCEPT ![nextG] = "dialing"]
       /\ pendingHubClean' =
            IF prevG > 0 /\ socketState[prevG] = "open"
            THEN pendingHubClean \cup {prevG}
            ELSE pendingHubClean
       /\ pendingCliClose' =
            IF prevG > 0 /\ socketState[prevG] = "open"
            THEN pendingCliClose \cup {prevG}
            ELSE pendingCliClose
       /\ UNCHANGED hubGen

\* Server accepts an in-flight WebSocket handshake for generation g (possibly out-of-order!).
\* Registers g in WebSocketHub and closes any prior open hubGen socket.
ServerAccept(g) ==
    /\ socketState[g] \in {"dialing", "aborted"}
    /\ LET prevHub == hubGen
           hadOpenPrev == prevHub > 0 /\ prevHub # g /\ socketState[prevHub] = "open"
           newStateG == IF socketState[g] = "dialing" THEN "open" ELSE "closed"
       IN
       /\ hubGen' = g
       /\ socketState' =
            IF hadOpenPrev
            THEN [socketState EXCEPT ![prevHub] = "closed", ![g] = newStateG]
            ELSE [socketState EXCEPT ![g] = newStateG]
       /\ pendingHubClean' =
            pendingHubClean
              \cup (IF hadOpenPrev THEN {prevHub} ELSE {})
              \cup (IF newStateG = "closed" THEN {g} ELSE {})
       /\ pendingCliClose' =
            pendingCliClose \cup (IF hadOpenPrev THEN {prevHub} ELSE {})
       /\ UNCHANGED <<clientGen, clientStatus>>

\* In-flight handshake fails/drops before reaching the server.
DialDrop(g) ==
    /\ socketState[g] \in {"dialing", "aborted"}
    /\ socketState' = [socketState EXCEPT ![g] = "closed"]
    /\ pendingCliClose' =
         IF socketState[g] = "dialing"
         THEN pendingCliClose \cup {g}
         ELSE pendingCliClose
    /\ UNCHANGED <<hubGen, clientGen, clientStatus, pendingHubClean>>

\* Browser WebSocket fires onopen for generation g
ClientOnOpen(g) ==
    /\ socketState[g] = "open"
    /\ IF FIXED_MODE
       THEN IF g = clientGen
            THEN /\ clientStatus' = "connected"
                 /\ UNCHANGED <<hubGen, clientGen, socketState, pendingHubClean, pendingCliClose>>
            ELSE \* Stale socket opened after client moved on -> ws.close() immediately
                 /\ socketState' = [socketState EXCEPT ![g] = "closed"]
                 /\ pendingHubClean' = pendingHubClean \cup {g}
                 /\ pendingCliClose' = pendingCliClose \cup {g}
                 /\ UNCHANGED <<hubGen, clientGen, clientStatus>>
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

\* Stutter once max generation is reached and all handshakes & cleanups have drained
DoneStutter ==
    /\ clientGen = MAX_GEN
    /\ \A g \in Gens : socketState[g] \notin {"dialing", "aborted"}
    /\ pendingHubClean = {}
    /\ pendingCliClose = {}
    /\ UNCHANGED vars

Next ==
    \/ ClientConnect
    \/ \E g \in Gens : ServerAccept(g)
    \/ \E g \in Gens : DialDrop(g)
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
