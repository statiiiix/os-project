# CPU scheduling and IPC

`cpu_scheduling_ipc.py` is the kernel of Team OS: every app anyone starts is a process here. It runs the processes on
2 simulated CPU cores with one of 7 scheduling algorithms, lets an AI pick the algorithm, and lets processes exchange
messages through mailboxes. The other parts plug into the same processes through the hooks below.

```bash
python3 cpu_scheduling_ipc.py                      # short demo without the window
python3 -m unittest tests.test_cpu_scheduling_ipc  # 31 tests
```

## Scheduling

| Algorithm | Picks next | Preemptive |
|---|---|---|
| First come, first served | earliest in the ready queue | no |
| Shortest job first | shortest predicted CPU burst | no |
| Shortest remaining time first | shortest predicted time left | yes |
| Most important first | smallest priority number, aged by 1 every 5 ticks | no |
| Most important first (can interrupt) | the same | yes |
| Round robin | ready queue order, time quantum q | at the end of each quantum |
| Multilevel feedback queues | Q0 (RR q), Q1 (RR 2q), Q2 (FCFS); demote after a full quantum, promote by aging | yes |

- Next-burst prediction: exponential average, τ = 0.5 × last burst + 0.5 × previous τ.
- Time quantum: chosen so about 80% of recent CPU bursts fit in one quantum (1 to 10 ticks).
- **How the AI chooses** compares every algorithm on the apps running now: average waiting time, turnaround time,
  response time, context switches and throughput.
- AI: a random forest (scikit-learn) trained in the background on 2000 simulated workloads. It predicts a score for
  every algorithm and switches only when another one is at least 3% better twice in a row.

## Threads and messages

- Threads: one per CPU core, one kernel worker for blocking steps (I/O, sleep, messages, teammates' steps) and one
  tuner. One `RLock` protects the process table and ready queue; idle cores sleep on a condition variable.
- Mailboxes: a bounded buffer of 16 messages with 3 semaphores (empty, full, mutex). Sending to a full mailbox or
  receiving from an empty one blocks the process (state Waiting) until it can continue.
- Limits: 64 processes in total and 40 per user, so a fork bomb can't take over.

## Hooks for the other parts

```python
import cpu_scheduling_ipc as kernel

kernel.registerStepHandler("mem", handler)    # program steps like "mem:alloc:200"; handler(process, words) returns "done" or "wait"
kernel.wakeProcess(processId, retryStep=True) # wake a process your handler made wait
kernel.registerApp(name, description, "cpu:2, mem:alloc:200, cpu:5")  # add an app to the launcher
kernel.startApp(session_id, name, priority=5)  # start an app for a signed-in user
kernel.killProcess(processId, reason)
kernel.addAdmissionHook(function)              # called when a process is created; raise an error to refuse it
kernel.addTerminationListener(function)        # called when a process ends: free what it held
kernel.addStopAllListener(function)            # called after "Stop all my apps" with the user, or None for everyone
kernel.logEvent(text, "info")                  # a line in "What's happening"
kernel.getSchedulerStatus()                    # CPUs, ready queue, apps per user, owners, CPU time per user, AI decisions
```

Step handlers run one at a time on the kernel worker thread, so they must not sleep. Program steps: `cpu:N`,
`io:DEVICE:N`, `sleep:N`, `send:MAILBOX:TEXT`, `recv:MAILBOX`, `spawn:APP`.

## Commands

| Command | Page | Who |
|---|---|---|
| `launch` | Apps → Start an app | everyone (High importance: admin) |
| `breakit`, `killall` | Try to break it | everyone |
| `ps`, `kill`, `recv` | Processes | everyone; only the owner or an admin can stop an app or read a mailbox |
| `schedalgo` | Settings → How apps share the CPU | admin |
| `schedml` | Settings → How the AI chooses | everyone |
