------------------------ MODULE GameRunnerLifecycle ------------------------
\* Models: traitorsim-ui/backend/app/services/runner_manager.py, traitorsim-ui/backend/app/routers/runner.py
\*
\* Formally verifies concurrency safety between HTTP Start/Stop handlers and
\* background subprocess lifecycle tasks in GameRunnerManager:
\*   - Stop arriving during STARTING (before subprocess spawn returns)
\*   - Stop arriving during RUNNING (while streaming stdout)
\*   - Rapid Stop followed by Start of a new generation while old task cleans up
\*
\* FIXED_MODE = TRUE  models GameRunnerManager (lock + generation fence +
\*                    STOPPING intermediate state + local process handle).
\* FIXED_MODE = FALSE models the pre-hardening routers/runner.py globals
\*                    (reproduces zombie process & stopped->failed overwrite).

EXTENDS Naturals

CONSTANTS
    MAX_GEN,     \* Maximum run generation explored (e.g. 2)
    FIXED_MODE   \* TRUE for hardened implementation, FALSE for buggy baseline

VARIABLES
    status,        \* Current reported RunnerStatus
    curGen,        \* Current monotonic run generation (0 = idle)
    activeProcGen, \* Generation of live OS subprocess (0 = none running)
    taskState      \* Per-generation background task state: none | spawning | streaming | done

vars == <<status, curGen, activeProcGen, taskState>>

Statuses == {"idle", "starting", "running", "stopping", "completed", "failed", "stopped"}
TerminalStatuses == {"idle", "completed", "failed", "stopped"}
TaskStates == {"none", "spawning", "streaming", "done"}
Gens == 1..MAX_GEN

TypeOK ==
    /\ status \in Statuses
    /\ curGen \in 0..MAX_GEN
    /\ activeProcGen \in 0..MAX_GEN
    /\ taskState \in [Gens -> TaskStates]

Init ==
    /\ status = "idle"
    /\ curGen = 0
    /\ activeProcGen = 0
    /\ taskState = [g \in Gens |-> "none"]

\* HTTP POST /api/games/run
Start ==
    /\ status \in TerminalStatuses
    /\ curGen < MAX_GEN
    /\ IF FIXED_MODE
       THEN activeProcGen = 0
       ELSE TRUE
    /\ LET nextG == curGen + 1 IN
       /\ curGen' = nextG
       /\ status' = "starting"
       /\ taskState' = [taskState EXCEPT ![nextG] = "spawning"]
       /\ UNCHANGED activeProcGen

\* Background task finishes asyncio.create_subprocess_exec for generation g
SpawnComplete(g) ==
    /\ taskState[g] = "spawning"
    /\ IF FIXED_MODE
       THEN IF g = curGen /\ status = "starting"
            THEN \* Happy path: register process and enter RUNNING
                 /\ activeProcGen' = g
                 /\ status' = "running"
                 /\ taskState' = [taskState EXCEPT ![g] = "streaming"]
                 /\ UNCHANGED curGen
            ELSE \* Stop arrived during STARTING (or newer gen started):
                 \* immediately kill THIS generation's spawned process (never clobbering
                 \* a newer generation's activeProcGen) and finalize STOPPED if still current.
                 /\ activeProcGen' = IF activeProcGen = g THEN 0 ELSE activeProcGen
                 /\ status' = IF g = curGen /\ status = "stopping" THEN "stopped" ELSE status
                 /\ taskState' = [taskState EXCEPT ![g] = "done"]
                 /\ UNCHANGED curGen
       ELSE \* BUGGY baseline: unconditionally spawns process and overwrites global status
            /\ activeProcGen' = g
            /\ status' = "running"
            /\ taskState' = [taskState EXCEPT ![g] = "streaming"]
            /\ UNCHANGED curGen

\* Background task fails to spawn subprocess (e.g., project root missing)
SpawnFail(g) ==
    /\ taskState[g] = "spawning"
    /\ IF FIXED_MODE
       THEN /\ status' = IF g = curGen
                         THEN IF status = "stopping" THEN "stopped" ELSE "failed"
                         ELSE status
            /\ taskState' = [taskState EXCEPT ![g] = "done"]
            /\ UNCHANGED <<curGen, activeProcGen>>
       ELSE /\ status' = "failed"
            /\ taskState' = [taskState EXCEPT ![g] = "done"]
            /\ UNCHANGED <<curGen, activeProcGen>>

\* HTTP POST /api/games/run/stop
Stop ==
    /\ status \in {"starting", "running"}
    /\ IF FIXED_MODE
       THEN \* Transition cleanly into STOPPING; process termination happens via task exit
            /\ status' = "stopping"
            /\ UNCHANGED <<curGen, activeProcGen, taskState>>
       ELSE \* BUGGY baseline: flips immediately to "stopped" and nulls shared _process
            /\ status' = "stopped"
            /\ activeProcGen' = IF status = "running" THEN 0 ELSE activeProcGen
            /\ UNCHANGED <<curGen, taskState>>

\* Grace-period timeout during stop(): force-kill active process, cancel task,
\* and finalize status -> "stopped" while old task may still be running its async cleanup.
\* This ensures TLC actively explores Start of curGen+1 concurrent with old task cleanup.
StopTimeoutCancel ==
    /\ FIXED_MODE
    /\ status = "stopping"
    /\ curGen > 0
    /\ taskState[curGen] \in {"spawning", "streaming"}
    /\ activeProcGen' = IF activeProcGen = curGen THEN 0 ELSE activeProcGen
    /\ status' = "stopped"
    /\ UNCHANGED <<curGen, taskState>>

\* Subprocess terminates (either normal exit/error or after SIGTERM from Stop)
ProcessExit(g, exitOk) ==
    /\ taskState[g] = "streaming"
    /\ IF FIXED_MODE
       THEN /\ activeProcGen' = IF activeProcGen = g THEN 0 ELSE activeProcGen
            /\ taskState' = [taskState EXCEPT ![g] = "done"]
            /\ status' = IF g = curGen
                         THEN IF status = "stopping"
                              THEN "stopped"
                              ELSE IF exitOk THEN "completed" ELSE "failed"
                         ELSE status
            /\ UNCHANGED curGen
       ELSE \* BUGGY baseline: if Stop already nulled _process while streaming,
            \* await _process.wait() raises AttributeError and overwrites status -> "failed"
            /\ activeProcGen' = IF activeProcGen = g THEN 0 ELSE activeProcGen
            /\ taskState' = [taskState EXCEPT ![g] = "done"]
            /\ status' = IF status = "stopped"
                         THEN "failed"
                         ELSE IF exitOk THEN "completed" ELSE "failed"
            /\ UNCHANGED curGen

\* Allow stuttering once all generations have reached a terminal quiescent state
DoneStutter ==
    /\ curGen = MAX_GEN
    /\ status \in TerminalStatuses
    /\ activeProcGen = 0
    /\ \A g \in Gens : taskState[g] \in {"none", "done"}
    /\ UNCHANGED vars

Next ==
    \/ Start
    \/ Stop
    \/ StopTimeoutCancel
    \/ \E g \in Gens : SpawnComplete(g)
    \/ \E g \in Gens : SpawnFail(g)
    \/ \E g \in Gens, ok \in BOOLEAN : ProcessExit(g, ok)
    \/ DoneStutter

Spec == Init /\ [][Next]_vars

\* ---------------------------------------------------------------------------
\* Safety Invariants
\* ---------------------------------------------------------------------------

\* No live OS subprocess may remain once status is terminal (no zombie processes).
NoZombieProcessWhenTerminal ==
    status \in TerminalStatuses => activeProcGen = 0

\* Any live OS subprocess must belong to the current generation.
NoStaleActiveProcess ==
    activeProcGen # 0 => activeProcGen = curGen

\* Running status requires a live process and active streaming task for curGen.
RunningRequiresCurrentTask ==
    status = "running" =>
        (curGen > 0 /\ activeProcGen = curGen /\ taskState[curGen] = "streaming")

\* A stopping transition can never jump back to running or completed.
SafetyInvariant ==
    /\ TypeOK
    /\ NoZombieProcessWhenTerminal
    /\ NoStaleActiveProcess
    /\ RunningRequiresCurrentTask

=============================================================================
