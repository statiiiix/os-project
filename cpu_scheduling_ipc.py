"""CPU scheduling + IPC for the team OS (Layan). Team OS: python3 -m gui gui --services cpu_scheduling_ipc
Alone: python3 cpu_scheduling_ipc.py   (the AI needs: pip3 install scikit-learn)"""
import heapq, itertools, math, queue, random, threading, time
from collections import deque
try:
    import security
except ImportError:
    security = None
class SchedulerError(Exception):
    pass

NEW, READY, RUNNING, WAITING, TERMINATED = "New", "Ready", "Running", "Waiting", "Terminated"
BUILT_IN_STEPS, DEVICES, EPSILON = ["cpu", "io", "sleep", "send", "recv", "spawn"], ["disk", "net", "printer", "console"], 0.000001
stepHandlers = {}

def parseProgram(programText):
    steps = []
    for text in str(programText).split(","):
        parts = [part.strip() for part in text.split(":")]
        kind, words, ticks = parts[0].lower(), parts[1:], None
        if kind == "":
            continue
        if kind not in BUILT_IN_STEPS and kind not in stepHandlers:
            raise ValueError(f"'{text.strip()}': unknown step type '{kind}'.")
        if kind in ("cpu", "sleep", "io") or (kind == "spawn" and len(words) == 2):
            if len(words) != (1 if kind in ("cpu", "sleep") else 2) or not words[-1].isdigit() or not 1 <= int(words[-1]) <= 100000:
                raise ValueError(f"'{text.strip()}' needs 1 to 100000 ticks, like cpu:3 or io:disk:2.")
            ticks = int(words[-1])
        elif not words or not words[0] or (kind == "send" and len(words) < 2):
            raise ValueError(f"'{text.strip()}' is missing its mailbox, message or app name.")
        steps.append([kind, [words[0], text.split(":", 2)[2].strip()] if kind == "send" else words, ticks])
    if not 1 <= len(steps) <= 50:
        raise ValueError("A program needs 1 to 50 steps, like cpu:3, io:disk:2, cpu:1")
    return steps if steps[0][0] == "cpu" else [["cpu", ["1"], 1]] + steps

class Process:
    def __init__(self, processId, processName, arrivalTime, steps, priority=5, ownerId="system", sessionId=None, parentProcessId=None):
        if not isinstance(priority, int) or priority < 0:
            raise ValueError("Priority must be a whole number >= 0 (0 = most important).")
        self.processId, self.processName, self.arrivalTime, self.steps = processId, processName, arrivalTime, steps
        self.priority, self.ownerId, self.sessionId, self.parentProcessId = priority, ownerId, sessionId, parentProcessId
        self.burstTime = sum(step[2] for step in steps if step[0] == "cpu")
        self.state, self.stepIndex, self.remaining = NEW, 0, steps[0][2]
        self.predictedBurst = float(steps[0][2])
        self.readySince = self.firstRunTime = self.completionTime = self.blockedSince = None
        self.cpuUsed = self.blockedTime = 0.0
        self.queueLevel, self.priorityOnCpu, self.lastCpu, self.queueOrder, self.sliceUsed = 0, priority, None, 0, 0.0
        self.killed, self.killReason, self.lastMessage, self.errorCount = False, None, None, 0
    def currentStep(self):
        return self.steps[self.stepIndex] if self.stepIndex < len(self.steps) else None
    def turnaroundTime(self):
        return None if self.completionTime is None else self.completionTime - self.arrivalTime
    def waitingTime(self):
        return None if self.completionTime is None else self.turnaroundTime() - self.cpuUsed - self.blockedTime
    def responseTime(self):
        return None if self.firstRunTime is None else self.firstRunTime - self.arrivalTime
    def describeState(self):
        if self.state == WAITING:
            step = self.currentStep()
            return {"io": f"Waiting for the {step[1][0]}", "sleep": "Sleeping", "recv": f"Waiting for a message in '{step[1][0]}'",
                    "file": "Waiting for a file", "mem": "Waiting for memory", "lock": "Waiting for a lock"}.get(step[0], f"Waiting ({step[0]})")
        return {NEW: "Waiting to start", READY: "Waiting for a CPU", RUNNING: f"Running on CPU {self.lastCpu}"}.get(self.state, "Stopped" if self.killed else "Finished")

def burstEstimate(process):
    return max(process.predictedBurst - (process.currentStep()[2] - process.remaining), 0.0)

ALGORITHMS = {"FCFS": "First come, first served", "SJF": "Shortest job first", "SRTF": "Shortest remaining time first",
              "PRIORITY": "Most important first", "PRIORITY_P": "Most important first (can interrupt)", "RR": "Take turns (round robin)",
              "MLFQ": "Multilevel feedback queues", "AUTO": "Automatic (AI picks)"}
METHODS = [name for name in ALGORITHMS if name != "AUTO"]

def resolveAlgorithm(name):
    for code, friendlyName in ALGORITHMS.items():
        if str(name).strip().lower() in (code.lower(), friendlyName.lower()):
            return code
    raise ValueError(f"Unknown method '{name}'. Choose one of: {', '.join(ALGORITHMS.values())}.")

class SchedulingPolicy:
    orderCounter = itertools.count()
    def __init__(self, algorithmName="RR", timeQuantum=2, agingInterval=5):
        self.name, self.timeQuantum, self.agingInterval, self.readyList = resolveAlgorithm(algorithmName), timeQuantum, agingInterval, []
        if self.name == "AUTO" or not isinstance(timeQuantum, int) or timeQuantum < 1:
            raise ValueError("Pick an algorithm (Automatic is a scheduler mode) and a whole-number quantum >= 1.")
        self.usesQuantum, self.preemptsOnArrival = self.name in ("RR", "MLFQ"), self.name in ("SRTF", "PRIORITY_P", "MLFQ")
    def describe(self):
        return ALGORITHMS[self.name] + (f", quantum {self.timeQuantum}" if self.usesQuantum else "")
    def aged(self, value, process, now, slowness=1):
        return max(0, value - int((now - process.readySince) // (slowness * self.agingInterval))) if self.agingInterval else value
    def sortKey(self, process, now):
        if self.name in ("SJF", "SRTF"):
            return (burstEstimate(process), process.arrivalTime, process.queueOrder)
        if self.name.startswith("PRIORITY"):
            return (self.aged(process.priority, process, now), process.arrivalTime, process.queueOrder)
        return (self.aged(process.queueLevel, process, now, 4) if self.name == "MLFQ" else 0, process.queueOrder)
    def add(self, process, now):
        process.state, process.readySince, process.queueOrder = READY, now, next(self.orderCounter)
        self.readyList.append(process)
    def bestReady(self, now):
        candidates = [(self.sortKey(process, now), process) for process in self.readyList if process.state == READY]
        return min(candidates)[1] if candidates else None
    def pick(self, now):
        chosen = self.bestReady(now)
        self.readyList = [process for process in self.readyList if process.state == READY and process is not chosen]
        if chosen is not None:
            chosen.sliceUsed, chosen.priorityOnCpu, chosen.queueLevel = 0.0, self.aged(chosen.priority, chosen, now), self.aged(chosen.queueLevel, chosen, now, 4)
        return chosen
    def sliceLength(self, process):
        if self.name == "RR":
            return min(self.timeQuantum - process.sliceUsed, process.remaining)
        if self.name == "MLFQ" and process.queueLevel < 2:
            return min(self.timeQuantum * (process.queueLevel + 1) - process.sliceUsed, process.remaining)
        return min(self.agingInterval, process.remaining) if self.name == "PRIORITY_P" and self.agingInterval else process.remaining
    def shouldPreempt(self, running, now):
        best = self.bestReady(now) if self.preemptsOnArrival else None
        if best is None:
            return False
        if self.name == "SRTF":
            return burstEstimate(best) < burstEstimate(running)
        if self.name == "PRIORITY_P":
            return self.aged(best.priority, best, now) < running.priorityOnCpu
        return self.aged(best.queueLevel, best, now, 4) < running.queueLevel

def endOfSlice(policy, process, usedWholeSlice, now):
    if policy.usesQuantum and usedWholeSlice:
        process.queueLevel = min(process.queueLevel + 1, 2) if policy.name == "MLFQ" else 0
        return "requeue"
    return "requeue" if policy.shouldPreempt(process, now) else "keep"

SAMPLE_WORKLOAD = "editor:0:3:1; compiler:1:12:4; music:2:2:1; backup:3:20:7; browser:4:5:2; indexer:6:9:5"

def parseWorkload(text):
    workload = []
    for entry in str(text).replace(",", ";").split(";"):
        parts = [part.strip() for part in entry.split(":")]
        try:
            workload.append((parts[0], float(parts[1]), int(parts[2]), int(parts[3]) if len(parts) > 3 else 0))
            assert workload[-1][2] > 0 and workload[-1][1] >= 0
        except (ValueError, IndexError, AssertionError):
            raise ValueError(f"'{entry.strip()}' must look like name:arrival:burst[:priority], e.g. P1:0:5:2 (burst > 0)")
    return workload

def simulate(workload, algorithmName, timeQuantum=2, agingInterval=5, switchCost=0.0):
    policy, processes = SchedulingPolicy(algorithmName, timeQuantum, agingInterval), []
    for number, entry in enumerate(parseWorkload(workload) if isinstance(workload, str) else workload, start=1):
        processes.append(Process(number, entry[0], entry[1], [["cpu", [str(entry[2])], entry[2]]], entry[3]))
        processes[-1].predictedBurst = entry[4] if len(entry) > 4 else entry[2]
    future = deque(sorted(processes, key=arrivalOrder))
    now = start = future[0].arrivalTime
    running, lastOnCpu, switches = None, None, 0
    while future or running or policy.bestReady(now):
        while future and future[0].arrivalTime <= now + EPSILON:
            policy.add(future[0], future.popleft().arrivalTime)
        if running is None:
            running = policy.pick(now)
            if running is None:
                now = future[0].arrivalTime
                continue
            if lastOnCpu not in (None, running):
                switches, now = switches + 1, now + switchCost
            running.firstRunTime = now if running.firstRunTime is None else running.firstRunTime
        wholeSlice = policy.sliceLength(running)
        sliceTicks = max(min(wholeSlice, future[0].arrivalTime - now) if policy.preemptsOnArrival and future else wholeSlice, EPSILON)
        now, lastOnCpu, running.remaining, running.cpuUsed = now + sliceTicks, running, running.remaining - sliceTicks, running.cpuUsed + sliceTicks
        running.sliceUsed += sliceTicks
        while future and future[0].arrivalTime <= now + EPSILON:
            policy.add(future[0], future.popleft().arrivalTime)
        if running.remaining < EPSILON:
            running.state, running.completionTime, running = TERMINATED, now, None
        elif endOfSlice(policy, running, sliceTicks >= wholeSlice - EPSILON, now) == "requeue":
            policy.add(running, now)
            running = None
    count = len(processes)
    return {"method": policy.describe(), "processes": processes, "switches": switches, "cpuBusy": sum(p.cpuUsed for p in processes) / (now - start),
            "throughput": count / (now - start),
            "averageWait": sum(p.waitingTime() for p in processes) / count, "averageTurnaround": sum(p.turnaroundTime() for p in processes) / count,
            "averageResponse": sum(p.responseTime() for p in processes) / count}

def arrivalOrder(process):
    return (process.arrivalTime, process.processId)

def compareAll(workload=SAMPLE_WORKLOAD, timeQuantum=2, switchCost=0.0):
    results = sorted((simulate(workload, name, timeQuantum, 5, switchCost) for name in METHODS), key=rankKey)
    return "\n".join(f"{rank}. {r['method']}: wait {r['averageWait']:.2f}, turnaround {r['averageTurnaround']:.2f}, response {r['averageResponse']:.2f}, "
                     f"{r['switches']} switches, throughput {r['throughput']:.2f} per tick"
                     for rank, r in enumerate(results, start=1))

def rankKey(result):
    return (result["averageWait"], result["averageResponse"])

FEATURES = ["number of apps", "average job length", "how different the lengths are", "longest vs average job", "how fast apps arrive",
            "how different the importance levels are", "how wrong the length guesses are"]

def describeWorkload(bursts, priorities, arrivals, guessError):
    count, average, averagePriority = len(bursts), sum(bursts) / len(bursts), sum(priorities) / len(priorities)
    spread = (sum((burst - average) ** 2 for burst in bursts) / count) ** 0.5
    prioritySpread = (sum((priority - averagePriority) ** 2 for priority in priorities) / count) ** 0.5
    return [count, average, spread / average, max(bursts) / average, count / max(max(arrivals) - min(arrivals), 1), prioritySpread, guessError]

def chooseQuantum(bursts):
    return min(10, max(1, round(sorted(bursts)[int(0.8 * (len(bursts) - 1))])))

def score(result):
    weights = [1 / (1 + p.priority) for p in result["processes"]]
    weightedWait = sum(w * p.waitingTime() for w, p in zip(weights, result["processes"])) / sum(weights)
    return weightedWait + result["averageResponse"] + 0.2 * max(p.waitingTime() for p in result["processes"])

def scoreAll(workload, timeQuantum):
    scores = {name: score(simulate(workload, name, timeQuantum, 5, 0.2)) for name in METHODS}
    return {name: value / max(min(scores.values()), EPSILON) for name, value in scores.items()}

def randomWorkload(generator):
    longShare, guessSpread, gap, workload, arrival = generator.random(), generator.uniform(0, 1.2), generator.choice([0, 2, 5]), [], 0
    for number in range(generator.randint(3, 20)):
        burst = generator.randint(15, 50) if generator.random() < longShare else generator.randint(1, 5)
        priority = generator.randint(0, 1) if generator.random() < 0.2 else generator.randint(3, 9)
        workload.append((f"P{number}", arrival, burst, priority, max(0.5, burst * math.exp(generator.gauss(0, guessSpread)))))
        arrival += generator.randint(0, gap)
    return workload

class SchedulingAdvisor:
    def __init__(self, workloadCount=2000):
        self.workloadCount, self.model, self.status, self.thread = workloadCount, None, "Not trained yet.", None
    def startTraining(self):
        if self.thread is None:
            self.thread = threading.Thread(target=self.train, name="ai-training", daemon=True)
            self.thread.start()
    def train(self):
        try:
            from sklearn.ensemble import RandomForestRegressor
        except ImportError:
            self.status = "scikit-learn isn't installed, so the OS compares quick simulations instead."
            return
        generator, rows, tables = random.Random(7), [], []
        for _ in range(self.workloadCount):
            workload = randomWorkload(generator)
            bursts = [entry[2] for entry in workload]
            guessError = sum(abs(entry[4] - entry[2]) / entry[2] for entry in workload) / len(workload)
            rows.append(describeWorkload(bursts, [entry[3] for entry in workload], [entry[1] for entry in workload], guessError))
            tables.append(scoreAll(workload, chooseQuantum(bursts)))
        split, targets = int(0.75 * len(rows)), [[table[name] for name in METHODS] for table in tables]
        testModel = RandomForestRegressor(n_estimators=40, max_depth=8, min_samples_leaf=4, random_state=0).fit(rows[:split], targets[:split])
        picks = [METHODS[list(row).index(min(row))] for row in testModel.predict(rows[split:])]
        modelCost = sum(table[pick] for pick, table in zip(picks, tables[split:])) / len(picks)
        fixedCosts = {name: sum(table[name] for table in tables[split:]) / len(picks) for name in METHODS}
        bestFixed = min(fixedCosts, key=fixedCosts.get)
        self.model = RandomForestRegressor(n_estimators=40, max_depth=8, min_samples_leaf=4, random_state=0).fit(rows, targets)
        clues = sorted(zip(self.model.feature_importances_, FEATURES), reverse=True)[:3]
        self.status = (f"Ready. A random forest (40 decision trees) learned from {len(rows)} simulated workloads. On ones it never saw, its picks were "
                       f"{100 * (modelCost - 1):.1f}% worse than perfect; always using '{ALGORITHMS[bestFixed]}' was {100 * (fixedCosts[bestFixed] - 1):.1f}% worse. "
                       f"It relies most on: {', '.join(name for importance, name in clues)}.")
    def predict(self, bursts, priorities, arrivals, timeQuantum, guessError=0.0):
        if self.model is None:
            return scoreAll([(f"P{i}", 0, max(1, round(b)), p) for i, (b, p) in enumerate(zip(bursts[:30], priorities[:30]))], timeQuantum)
        return dict(zip(METHODS, self.model.predict([describeWorkload(bursts, priorities, arrivals, guessError)])[0]))

class LiveCpuScheduler:
    def __init__(self, algorithmName="RR", timeQuantum=2, agingInterval=5, cpuCount=2, timeUnitSeconds=0.02, maxProcessCount=64,
                 maxProcessesPerUser=None, ipcManager=None, ioBackend=None, advisor=None, smoothingFactor=0.5):
        self.autoMode = resolveAlgorithm(algorithmName) == "AUTO"
        self.policy = SchedulingPolicy("RR" if self.autoMode else algorithmName, timeQuantum, agingInterval)
        self.cpuCount, self.timeUnitSeconds, self.maxProcessCount, self.maxProcessesPerUser = cpuCount, timeUnitSeconds, maxProcessCount, maxProcessesPerUser
        self.ipcManager, self.ioBackend, self.advisor, self.smoothingFactor = ipcManager or IpcManager(), ioBackend, advisor, smoothingFactor
        self.lock = threading.RLock()
        self.endedCondition, self.readyCondition = threading.Condition(self.lock), threading.Condition(self.lock)
        self.processTable, self.countByOwner, self.timers, self.kernelQueue = {}, {}, [], queue.Queue()
        self.pidCounter, self.eventIds, self.liveCount, self.switchCount, self.finishedCount, self.waitSum = itertools.count(1), itertools.count(1), 0, 0, 0, 0.0
        self.runningOnCpu, self.busyTicks, self.interrupts = [None] * cpuCount, [0.0] * cpuCount, [threading.Event() for _ in range(cpuCount)]
        self.bursts, self.guessErrors, self.arrivals, self.events, self.decisions = deque(maxlen=50), deque(maxlen=50), deque(maxlen=100), deque(maxlen=300), deque(maxlen=20)
        self.admissionHooks, self.terminationListeners, self.threads, self.lastLogged = [], [], [], {}
        self.bootTime, self.firstTick, self.stopping, self.lastSuggestion = time.monotonic(), None, False, None
    def now(self):
        return (time.monotonic() - self.bootTime) / self.timeUnitSeconds
    def start(self):
        with self.lock:
            for target, arguments in ([] if self.threads else [(self.coreLoop, (cpu,)) for cpu in range(self.cpuCount)] + [(self.kernelWorker, ()), (self.tunerLoop, ())]):
                self.threads.append(threading.Thread(target=target, args=arguments, daemon=True))
                self.threads[-1].start()
        if self.autoMode and self.advisor:
            self.advisor.startTraining()
    def stop(self):
        with self.lock:
            self.stopping = True
            for interrupt in self.interrupts:
                interrupt.set()
            self.readyCondition.notify_all()
        self.kernelQueue.put(None)
        for thread in self.threads:
            thread.join(2)
    def logEvent(self, text, level="info", ownerId=None, throttleKey=None):
        with self.lock:
            if throttleKey and time.monotonic() - self.lastLogged.get(throttleKey, 0) < 1:
                return
            self.lastLogged = {} if len(self.lastLogged) > 1000 else self.lastLogged
            self.lastLogged[throttleKey] = time.monotonic()
            self.events.append({"id": next(self.eventIds), "time": time.strftime("%H:%M:%S"), "text": text, "level": level, "owner": ownerId})
    def createProcess(self, processName, burstTime=0, priority=5, ownerId="system", parentProcessId=None, programText=None, sessionId=None):
        if not programText and (not isinstance(burstTime, int) or burstTime <= 0):
            raise ValueError("Give the app a program or a positive whole-number burst time.")
        process = Process(next(self.pidCounter), str(processName).strip() or "app", self.now(),
                          parseProgram(programText) if programText else [["cpu", [str(burstTime)], burstTime]], priority, ownerId, sessionId, parentProcessId)
        with self.lock:
            parent = self.processTable.get(parentProcessId)
            if parentProcessId is not None and (parent is None or parent.state == TERMINATED or parent.killed):
                raise SchedulerError(f"The parent app #{parentProcessId} isn't running.")
            if self.maxProcessesPerUser and ownerId != "system" and self.countByOwner.get(ownerId, 0) >= self.maxProcessesPerUser:
                raise SchedulerError(f"{ownerId} already has {self.maxProcessesPerUser} apps (the limit). Stop some first.")
            if self.liveCount >= self.maxProcessCount or self.stopping:
                raise SchedulerError(f"The system is full ({self.maxProcessCount} apps). Try again in a moment.")
            self.processTable[process.processId], self.liveCount = process, self.liveCount + 1
            self.countByOwner[ownerId] = self.countByOwner.get(ownerId, 0) + 1
        try:
            for hook in self.admissionHooks:
                hook(process)
        except Exception:
            with self.lock:
                del self.processTable[process.processId]
                self.liveCount, self.countByOwner[ownerId] = self.liveCount - 1, self.countByOwner[ownerId] - 1
            raise
        with self.lock:
            self.firstTick = process.arrivalTime if self.firstTick is None else self.firstTick
            self.arrivals.append(process.arrivalTime)
            if process.killed:
                self.terminate(process)
            else:
                self.makeReady(process, True)
        self.logEvent(f"{ownerId} started {process.processName} (app #{process.processId}).", "info", ownerId, "start:" + ownerId)
        return process.processId
    def getProcess(self, processId):
        with self.lock:
            if processId not in self.processTable:
                raise SchedulerError(f"There is no app #{processId}.")
            return self.processTable[processId]
    def killProcess(self, processId, reason=None):
        with self.lock:
            process = self.getProcess(processId)
            if process.state == TERMINATED:
                raise SchedulerError(f"App #{processId} has already ended.")
            process.killed, process.killReason, stateBefore = True, reason, process.state
            if stateBefore == RUNNING:
                self.interrupts[process.lastCpu].set()
            elif stateBefore != NEW:
                self.terminate(process)
        return f"App #{processId} ({process.processName}) was stopped" + (" while waiting." if stateBefore == WAITING else ".")
    def setAlgorithm(self, algorithmName, timeQuantum=None, keepAuto=False):
        code = resolveAlgorithm(algorithmName)
        with self.lock:
            self.autoMode, newPolicy = code == "AUTO" or keepAuto, SchedulingPolicy(self.policy.name if code == "AUTO" else code, timeQuantum or self.policy.timeQuantum, self.policy.agingInterval)
            for process in self.policy.readyList:
                if process.state == READY:
                    newPolicy.add(process, process.readySince)
            self.policy = newPolicy
            for interrupt in self.interrupts:
                interrupt.set()
            self.readyCondition.notify_all()
        if self.autoMode and self.advisor:
            self.advisor.startTraining()
        return ALGORITHMS["AUTO"] if self.autoMode else newPolicy.describe()
    def getStatus(self):
        with self.lock:
            elapsed = max(self.now() - (self.firstTick or self.now()), EPSILON) * self.cpuCount
            return {"method": self.policy.describe(), "mode": "Automatic (AI picks)" if self.autoMode else "Manual", "cpuBusyPercent": round(100 * sum(self.busyTicks) / elapsed, 1),
                    "cpus": [f"#{p.processId} {p.processName}" if p else "idle" for p in self.runningOnCpu], "running": self.liveCount, "finished": self.finishedCount,
                    "readyQueue": [p.processId for p in self.policy.readyList if p.state == READY], "contextSwitches": self.switchCount,
                    "averageWait": round(self.waitSum / self.finishedCount, 2) if self.finishedCount else None, "appsPerUser": dict(self.countByOwner), "decisions": list(self.decisions),
                    "cpuTicksPerUser": {owner: round(sum(p.cpuUsed for p in self.processTable.values() if p.ownerId == owner), 1) for owner in self.countByOwner},
                    "appOwners": {pid: p.ownerId for pid, p in self.processTable.items() if p.state != TERMINATED}}
    def processRows(self, ownerId=None):
        with self.lock:
            return [{"app": f"{p.processName} #{p.processId}", "owner": p.ownerId, "state": p.describeState(), "priority": p.priority, "cpu": f"{p.cpuUsed:.0f} of {p.burstTime} ticks"}
                    for p in self.processTable.values() if p.state != TERMINATED and ownerId in (None, p.ownerId)]
    def waitUntilAllFinished(self, timeoutSeconds=10):
        deadline = time.monotonic() + timeoutSeconds
        with self.lock:
            while self.liveCount and time.monotonic() < deadline:
                self.endedCondition.wait(deadline - time.monotonic())
        if self.threads:
            self.kernelQueue.join()
        return self.liveCount == 0
    def makeReady(self, process, isArrival=False):
        self.policy.add(process, self.now())
        self.readyCondition.notify()
        if isArrival and self.policy.preemptsOnArrival and None not in self.runningOnCpu:
            for interrupt in self.interrupts:
                interrupt.set()
    def terminate(self, process):
        process.state, process.completionTime = TERMINATED, self.now()
        process.blockedTime += process.completionTime - process.blockedSince if process.blockedSince is not None else 0
        self.liveCount, self.countByOwner[process.ownerId] = self.liveCount - 1, self.countByOwner[process.ownerId] - 1
        if not process.killed:
            self.finishedCount, self.waitSum = self.finishedCount + 1, self.waitSum + process.waitingTime()
        if len(self.processTable) > 400:
            self.processTable = {pid: p for pid, p in self.processTable.items() if p.state != TERMINATED or p is process}
        self.kernelQueue.put(("ended", process, None))
        self.endedCondition.notify_all()
    def nextStep(self, process):
        process.stepIndex += 1
        step = process.currentStep()
        if step is None:
            self.terminate(process)
        elif step[0] == "cpu":
            process.remaining = step[2]
            self.makeReady(process, True)
        else:
            process.state, process.blockedSince = WAITING, self.now()
            self.kernelQueue.put(("step", process, process.stepIndex))
    def wakeProcess(self, processId, retryStep=False, errorMessage=None):
        with self.lock:
            process = self.processTable.get(processId)
            if process is None or process.state != WAITING:
                return False
            if errorMessage:
                process.errorCount += 1
                self.kernelQueue.put(("error", process, errorMessage))
            if retryStep:
                self.kernelQueue.put(("step", process, process.stepIndex))
                return True
            process.blockedTime, process.blockedSince = process.blockedTime + self.now() - process.blockedSince, None
            self.nextStep(process)
            return True
    def kernelWorker(self):
        while True:
            try:
                job = self.kernelQueue.get(timeout=max(self.timers[0][0] - time.monotonic(), 0) if self.timers else None)
            except queue.Empty:
                job = ("timer", None, None)
            while self.timers and self.timers[0][0] <= time.monotonic():
                self.wakeProcess(heapq.heappop(self.timers)[1])
            if job is None:
                return
            kind, process, detail = job
            try:
                if kind == "step":
                    self.runStep(process, detail)
                elif kind == "error":
                    self.tellOwner(process, f"{process.processName} #{process.processId}: {detail.rstrip('.')}. It carries on.", "warning")
                elif kind == "ended":
                    for listener in self.terminationListeners:
                        try:
                            listener(process)
                        except Exception as problem:
                            self.logEvent(f"Clean-up of app #{process.processId} hit an error: {problem}", "error")
                    self.tellOwner(process, f"{process.processName} #{process.processId} " + (f"was stopped: {process.killReason or 'no reason given'}."
                                   if process.killed else f"finished (waited {process.waitingTime():.0f} ticks for a CPU)."), "warning" if process.killed else "info")
            except Exception as problem:
                self.logEvent(f"The kernel caught an error and carried on: {problem}", "error", None, "kernel")
            if kind != "timer":
                self.kernelQueue.task_done()
    def tellOwner(self, process, text, level):
        self.logEvent(text, level, process.ownerId, f"{level}:{process.ownerId}:{process.processName}")
        self.ipcManager.send("kernel", "inbox:" + process.ownerId, text, process.ownerId)
    def runStep(self, process, stepIndex):
        if process.state != WAITING or process.stepIndex != stepIndex:
            return
        step, processId, result, error = process.steps[stepIndex], process.processId, "wait", None
        def ioFinished(wasSuccessful, message=None):
            self.wakeProcess(processId, False, None if wasSuccessful else f"I/O error on the {step[1][0]}: {message}")
        def tryAgain():
            self.wakeProcess(processId, True)
        try:
            if step[0] == "io" and self.ioBackend:
                self.ioBackend.startIo(processId, step[1][0], step[2], ioFinished)
            elif step[0] in ("io", "sleep"):
                if step[0] == "io" and step[1][0] not in DEVICES:
                    raise ValueError(f"there is no device called '{step[1][0]}'")
                heapq.heappush(self.timers, (time.monotonic() + step[2] * self.timeUnitSeconds, processId))
            elif step[0] == "send":
                result = "done" if self.ipcManager.send(f"{process.processName} #{processId}", step[1][0], step[1][1], process.ownerId, tryAgain) else "wait"
            elif step[0] == "recv":
                message = self.ipcManager.receive(process.ownerId, step[1][0], tryAgain)
                process.lastMessage, result = (message["message"], "done") if message else (None, "wait")
            elif step[0] == "spawn":
                self.createProcess(step[1][0], step[2] or 0, process.priority, process.ownerId, processId, None if step[2] else getAppProgram(step[1][0]), process.sessionId)
                result = "done"
            else:
                result = stepHandlers[step[0]](process, list(step[1]))
                if result not in ("done", "wait"):
                    raise ValueError(f"the {step[0]} handler answered {result!r}")
        except Exception as problem:
            result, error = "done", ("I/O error" if step[0] == "io" else f"'{':'.join([step[0]] + step[1])}' failed") + f": {problem}"
        if result == "done":
            self.wakeProcess(processId, False, error)
    def coreLoop(self, cpu):
        current, lastOnCpu, ranTicks, sliceTicks = None, None, 0.0, 0.0
        while not self.stopping:
            with self.lock:
                if current is not None:
                    current.remaining, current.cpuUsed, self.busyTicks[cpu] = current.remaining - ranTicks, current.cpuUsed + ranTicks, self.busyTicks[cpu] + ranTicks
                    current.sliceUsed += ranTicks
                    if current.killed:
                        self.terminate(current)
                        current = None
                    elif current.remaining < EPSILON:
                        burst = current.currentStep()[2]
                        self.bursts.append(burst)
                        self.guessErrors.append(abs(current.predictedBurst - burst) / burst)
                        current.predictedBurst = self.smoothingFactor * burst + (1 - self.smoothingFactor) * current.predictedBurst
                        self.nextStep(current)
                        current = None
                    elif endOfSlice(self.policy, current, ranTicks >= sliceTicks, self.now()) == "requeue":
                        self.makeReady(current)
                        current = None
                while current is None and not self.stopping:
                    current = self.runningOnCpu[cpu] = self.policy.pick(self.now())
                    if current is None:
                        self.readyCondition.wait()
                    elif current is not lastOnCpu:
                        self.switchCount += 1 if lastOnCpu is not None else 0
                        current.state, current.lastCpu, lastOnCpu = RUNNING, cpu, current
                        current.firstRunTime = self.now() if current.firstRunTime is None else current.firstRunTime
                    else:
                        current.state = RUNNING
                if self.stopping:
                    return
                sliceTicks = max(self.policy.sliceLength(current), 0.01)
                self.interrupts[cpu].clear()
            startTime = time.monotonic()
            interrupted = self.interrupts[cpu].wait(sliceTicks * self.timeUnitSeconds)
            ranTicks = min((time.monotonic() - startTime) / self.timeUnitSeconds, sliceTicks) if interrupted else sliceTicks
    def tunerLoop(self):
        while not self.stopping:
            time.sleep(0.5)
            with self.lock:
                quantum = chooseQuantum(list(self.bursts)) if len(self.bursts) >= 5 else self.policy.timeQuantum
                if quantum != self.policy.timeQuantum:
                    self.policy.timeQuantum = quantum
                    self.decide(f"Time slice set to {quantum} tick(s), so most CPU bursts fit in one slice.")
                live = [p for p in self.processTable.values() if p.state in (READY, RUNNING, WAITING)]
                current, guessError = self.policy.name, sum(self.guessErrors) / max(len(self.guessErrors), 1)
            if self.autoMode and self.advisor and len(live) >= 2:
                predicted = self.advisor.predict([max(p.predictedBurst, 0.5) for p in live], [p.priority for p in live],
                                                 [t for t in self.arrivals if t > self.now() - 100] or [0], quantum, guessError)
                best = min(predicted, key=predicted.get)
                if predicted[current] - predicted[best] > 0.03 and best == self.lastSuggestion and self.autoMode:
                    self.setAlgorithm(best, None, True)
                    self.decide(f"The AI switched to '{ALGORITHMS[best]}' for {len(live)} apps.")
                self.lastSuggestion = best
    def decide(self, text):
        self.decisions.append(f"{time.strftime('%H:%M:%S')} {text}")
        self.logEvent(text)

class Mailbox:
    def __init__(self, ownerId, capacity):
        self.ownerId, self.messages, self.receiveWaiters, self.sendWaiters = ownerId, deque(), [], []
        self.emptySlots, self.fullSlots, self.mutex = threading.Semaphore(capacity), threading.Semaphore(0), threading.Lock()

class IpcManager:
    def __init__(self, capacity=16):
        self.capacity, self.mailboxes, self.lock = capacity, {}, threading.Lock()
    def getMailbox(self, name, ownerIfNew):
        with self.lock:
            if name not in self.mailboxes and (not str(name).strip() or len(name) > 40 or len(self.mailboxes) >= 200):
                raise ValueError("A mailbox name must be 1 to 40 characters (at most 200 mailboxes).")
            return self.mailboxes.setdefault(name, Mailbox(ownerIfNew, self.capacity))
    def send(self, senderId, name, text, ownerIfNew, onRoom=None):
        box = self.getMailbox(name, ownerIfNew)
        with box.mutex:
            wasSent, waiters = box.emptySlots.acquire(False), []
            if wasSent:
                box.messages.append({"from": senderId, "message": text, "time": time.strftime("%H:%M:%S")})
                box.fullSlots.release()
                waiters, box.receiveWaiters = box.receiveWaiters, []
            elif onRoom:
                box.sendWaiters.append(onRoom)
        for tryAgain in waiters:
            tryAgain()
        return wasSent
    def receive(self, receiverId, name, onMessage=None, isAdmin=False):
        box = self.getMailbox(name, receiverId)
        if box.ownerId != receiverId and not isAdmin:
            raise PermissionError(f"Mailbox '{name}' belongs to {box.ownerId}.")
        with box.mutex:
            message, waiters = box.messages.popleft() if box.fullSlots.acquire(False) else None, []
            if message:
                box.emptySlots.release()
                waiters, box.sendWaiters = box.sendWaiters, []
            elif onMessage:
                box.receiveWaiters.append(onMessage)
        for tryAgain in waiters:
            tryAgain()
        return message

appCatalog, appNames = {}, []

def registerStepHandler(stepKind, handlerFunction, usageText=""):
    stepHandlers[stepKind.strip().lower()] = handlerFunction

def registerApp(appName, description, programText, ownerId="system"):
    if appName not in appCatalog:
        appNames.append(appName)
    appCatalog[appName] = {"description": description, "program": programText, "owner": ownerId}

def getAppProgram(appName):
    if appName not in appCatalog:
        raise ValueError(f"there is no app called '{appName}'")
    return appCatalog[appName]["program"]

for appName, description, program in [("Text editor", "Mostly waits for typing.", "cpu:1, io:console:4, cpu:1, io:console:4, cpu:1"),
        ("Web browser", "Loads pages from the network.", "cpu:2, io:net:6, cpu:3, io:net:6, cpu:2"), ("Video export", "Long, heavy CPU work.", "cpu:80, io:disk:5, cpu:40"),
        ("Calculator", "A tiny job.", "cpu:2"), ("Alarm clock", "Sleeps without using the CPU, then rings.", "cpu:1, sleep:100, cpu:1"),
        ("Chat sender", "Sends a message to the 'chat' mailbox.", "cpu:1, send:chat:Hi from the chat app, cpu:1"),
        ("Chat reader", "Waits for a message in the 'chat' mailbox.", "cpu:1, recv:chat, cpu:2"),
        ("Installer", "Starts two helper apps (child processes).", "cpu:2, spawn:Calculator, spawn:Web browser, cpu:2"),
        ("Fork bomb", "Copies itself again and again.", "cpu:1, spawn:Fork bomb, spawn:Fork bomb, cpu:1"), ("Runaway app", "Never stops until you stop it.", "cpu:100000"),
        ("Broken app", "Has failing steps, to show errors don't crash anything.", "cpu:1, io:scanner:3, cpu:1, spawn:No such app, cpu:1")]:
    registerApp(appName, description, program)

class TeamIoBackend:
    def startIo(self, processId, deviceName, ticks, onFinished):
        def requestDone(request):
            onFinished(str(getattr(request.status, "value", request.status)) == "COMPLETED", request.error_msg)
        ioManager = io_management.getSharedIoManager()
        if deviceName not in ioManager.devices and deviceName + "0" in ioManager.devices:
            deviceName += "0"
        ioManager.submit_io(pid=processId, device_id=deviceName, op_type="READ", size_kb=64 * ticks, blocking=False, callback=requestDone)
try:
    import io_management
    teamIo = TeamIoBackend() if hasattr(io_management, "getSharedIoManager") else None
except Exception:
    teamIo = None
kernelIpc, kernelAdvisor = IpcManager(), SchedulingAdvisor()
kernel = LiveCpuScheduler("AUTO", 2, 5, 2, 0.02, 64, 40, kernelIpc, teamIo, kernelAdvisor)

wakeProcess, killProcess, logEvent, getSchedulerStatus = kernel.wakeProcess, kernel.killProcess, kernel.logEvent, kernel.getStatus
addAdmissionHook, addTerminationListener = kernel.admissionHooks.append, kernel.terminationListeners.append
stopAllListeners = []   # called with the user whose apps were all stopped, or None for everyone's
addStopAllListener = stopAllListeners.append

def resourceName(process):
    return f"process:{id(kernel)}-{process.processId}"

def protectProcess(process):
    if security and process.sessionId:
        security.sys_register_resource(process.sessionId, resourceName(process), "rwx------")

def unprotectProcess(process):
    if security and process.sessionId:
        security.sys_remove_resource(resourceName(process))
kernel.admissionHooks.append(protectProcess)
kernel.terminationListeners.append(unprotectProcess)
IMPORTANCE = {"High": 1, "Normal": 5, "Low": 8}

def getCaller(session_id):
    if security is None:
        raise RuntimeError("security.py not found: run the OS from the repo's main folder.")
    user = security.sys_get_current_user(session_id)
    return user["username"], user["role"]

def startApp(session_id, appName, priority=5):
    username, role = getCaller(session_id)
    kernel.start()
    return kernel.createProcess(appName, 0, priority, username, None, getAppProgram(appName), session_id)

def sysLaunch(session_id, appName: str, copies: int = 1, importance: str = "Normal"):
    username, role = getCaller(session_id)
    if importance not in IMPORTANCE or not 1 <= copies <= 100:
        raise ValueError("Choose High, Normal or Low importance and 1 to 100 copies.")
    if IMPORTANCE[importance] < IMPORTANCE["Normal"]:
        security.sys_require_role(session_id, "admin")
    kernel.start()
    for started in range(copies):
        try:
            kernel.createProcess(appName, 0, IMPORTANCE[importance], username, None, getAppProgram(appName), session_id)
        except SchedulerError as refusal:
            return f"Started {started} × {appName}; the rest were refused. {refusal}"
    return f"Started {copies} × {appName}."

def sysBreakIt(session_id, attack: str):
    howMany = {"Launch 100 apps": 100, "Fork bomb": 1, "Runaway app": 1, "Broken app": 1}
    if attack not in howMany:
        raise ValueError(f"Choose one of: {', '.join(howMany)}.")
    return sysLaunch(session_id, "Video export" if attack == "Launch 100 apps" else attack, howMany[attack]) + " Watch the Dashboard and What's happening."

def sysApps(session_id):
    username, role = getCaller(session_id)
    return kernel.processRows(None if role == "admin" else username)

def sysKill(session_id, processId: int):
    username, role = getCaller(session_id)
    security.sys_check_permission(session_id, resourceName(kernel.getProcess(processId)), "kill")
    return kernel.killProcess(processId, f"stopped by {username}")

def sysStopAll(session_id):
    username, role = getCaller(session_id)
    with kernel.lock:
        targets = [pid for pid, p in kernel.processTable.items() if p.state != TERMINATED and (role == "admin" or p.ownerId == username)]
        for processId in targets:
            kernel.killProcess(processId, "stopped by " + username)
    for listener in list(stopAllListeners):
        try:
            listener(None if role == "admin" else username)
        except Exception as error:
            kernel.logEvent(f"A Stop all listener failed: {error}", "warning")
    return f"Stopped {len(targets)} app(s)."

def sysMethod(session_id, method: str, timeQuantum: int = 2):
    security.sys_require_role(session_id, "admin")
    kernel.start()
    return f"The CPU now uses: {kernel.setAlgorithm(method, max(1, min(timeQuantum, 50)))}."

def sysAi(session_id):
    getCaller(session_id)
    with kernel.lock:
        workload = [(f"{p.processName}#{p.processId}", 0, max(1, round(p.predictedBurst)), p.priority) for p in kernel.processTable.values() if p.state != TERMINATED][:30]
    status = kernel.getStatus()
    return (f"{kernelAdvisor.status}\nMode: {status['mode']}. Using: {status['method']}.\n" + "\n".join(status["decisions"][-5:])
            + "\n\nAll methods on " + ("the apps running now:\n" if len(workload) > 1 else "sample apps:\n") + compareAll(workload if len(workload) > 1 else SAMPLE_WORKLOAD, kernel.policy.timeQuantum, 0.2))

def sysRead(session_id, mailbox: str = ""):
    username, role = getCaller(session_id)
    messages = []
    while len(messages) < 100:
        message = kernelIpc.receive(username, mailbox or "inbox:" + username, None, role == "admin")
        if message is None:
            break
        messages.append(message)
    return messages or "No new messages."

def cpuPanel(session_id):
    getCaller(session_id)
    status = kernel.getStatus()
    panel = {"Method": status["method"], "Mode": status["mode"], "CPU busy": f"{status['cpuBusyPercent']}%", "Apps running": status["running"],
             "Waiting for a CPU": len(status["readyQueue"]), "Average wait (ticks)": status["averageWait"], "Last decision": (status["decisions"] or ["none yet"])[-1]}
    panel.update({f"CPU {cpu}": app for cpu, app in enumerate(status["cpus"])})
    return panel

def appsPanel(session_id):
    rows = sysApps(session_id)[:50]
    for row in rows:
        row["_actions"] = [["Stop", "kill", {"processId": int(row["app"].rsplit("#", 1)[1])}]]
    return rows or [{"app": "No apps running. Start one from the Apps tab."}]

def feed(session_id, afterEventId=0):
    username, role = getCaller(session_id)
    with kernel.lock:
        return [{key: e[key] for key in ("id", "time", "text", "level")} for e in kernel.events if e["id"] > afterEventId and (role == "admin" or e["owner"] in (None, username))]
COMMANDS = [
    ("launch", sysLaunch, False, "Start an app", "Apps", "Start one or more copies of an app.", {"appName": appNames, "importance": list(IMPORTANCE)}, None),
    ("breakit", sysBreakIt, False, "Try to break it", "Try to break it", "Floods, fork bombs, runaway and broken apps: see how the OS copes.",
     {"attack": ["Launch 100 apps", "Fork bomb", "Runaway app", "Broken app"]}, "Start this attack?"),
    ("killall", sysStopAll, False, "Stop all my apps", "Try to break it", "Stops every app you started (admins: everyone's).", None, "Stop all apps?"),
    ("ps", sysApps, False, "All apps", "Processes", "Every running app and what it is doing.", None, None),
    ("kill", sysKill, False, "Stop an app", "Processes", "Stops one app straight away.", None, "Stop this app?"),
    ("recv", sysRead, False, "Read my messages", "Processes", "Your inbox, or a mailbox you own.", None, None),
    ("schedalgo", sysMethod, True, "How apps share the CPU", "Settings", "Pick a method, or let the AI pick.", {"method": list(ALGORITHMS.values())}, None),
    ("schedml", sysAi, False, "How the AI chooses", "Settings", "What the AI learned, what it decided, and every method compared.", None, None)]

def register(console):
    for name, function, adminOnly, title, group, helpText, choices, confirm in COMMANDS:
        console.register(name, function, admin_only=adminOnly)
        if hasattr(console, "describe"):
            console.describe(name, title, group, helpText, choices, confirm)
    if hasattr(console, "registerPanel"):
        console.registerPanel("CPUs", cpuPanel)
        console.registerPanel("Apps running", appsPanel)
    if hasattr(console, "registerFeed"):
        console.registerFeed(feed)
    kernel.start()

if __name__ == "__main__":
    print(compareAll(), "\n\nTraining the AI...")
    kernelAdvisor.train()
    print(kernelAdvisor.status)
    kernel.start()
    for appName in ["Video export", "Text editor", "Chat reader", "Chat sender", "Installer", "Broken app", "Runaway app"]:
        kernel.createProcess(appName, 0, 5, "layan", None, getAppProgram(appName))
    time.sleep(0.3)
    kernel.killProcess(7, "the demo stopped it")
    kernel.waitUntilAllFinished(15)
    print("\n".join(f"{event['time']} {event['text']}" for event in kernel.events))
