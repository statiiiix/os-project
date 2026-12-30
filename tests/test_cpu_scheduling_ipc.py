"""Tests for CPU scheduling and IPC (Layan). Run: python3 -m unittest tests.test_cpu_scheduling_ipc

The simulator tests feed general workloads to the scheduler and compare the results with the rules from the
CSAI 350 CPU scheduling lecture. The live tests run the real multithreaded scheduler with a tiny time unit."""
import threading
import time
import unittest

import cpu_scheduling_ipc as cpu


def waitFor(condition, seconds=3):
    deadline = time.time() + seconds
    while time.time() < deadline and not condition():
        time.sleep(0.005)
    return condition()


def workloadFromText(text):
    """'P1:0:24; P2:0:3' -> [(name, arrival, burst, priority), ...]"""
    workload = []
    for entry in text.split(";"):
        parts = [part.strip() for part in entry.split(":")]
        priority = int(parts[3]) if len(parts) > 3 else 0
        workload.append((parts[0], float(parts[1]), int(parts[2]), priority))
    return workload


def averageWait(text, algorithmName, timeQuantum=2, agingInterval=5):
    return cpu.simulate(workloadFromText(text), algorithmName, timeQuantum, agingInterval)["averageWait"]


class SimulatorTests(unittest.TestCase):
    def test_lectureAnswers(self):
        """The general algorithms reproduce the waiting times worked out in the lecture."""
        self.assertAlmostEqual(averageWait("P1:0:24; P2:0:3; P3:0:3", "FCFS"), 17)
        self.assertAlmostEqual(averageWait("P1:0:6; P2:0:8; P3:0:7; P4:0:3", "SJF"), 7)
        self.assertAlmostEqual(averageWait("P1:0:8; P2:1:4; P3:2:9; P4:3:5", "SRTF"), 6.5)
        self.assertAlmostEqual(averageWait("P1:0:10:3; P2:0:1:1; P3:0:2:4; P4:0:1:5; P5:0:5:2", "PRIORITY", agingInterval=None), 8.2)
        self.assertAlmostEqual(averageWait("P1:0:24; P2:0:3; P3:0:3", "RR", timeQuantum=4), 17 / 3)

    def test_arrivalTimesAreRespected(self):
        """Non-preemptive SJF only chooses among processes that have already arrived."""
        self.assertAlmostEqual(averageWait("P1:0:6; P2:2:8; P3:4:7; P4:5:3", "SJF"), 5)

    def test_roundRobinNewArrivalGoesFirst(self):
        """A process that arrives during a quantum joins the ready queue before the preempted one."""
        result = cpu.simulate(workloadFromText("A:0:6; B:3:1"), "RR", 2)
        self.assertEqual(result["processes"][1].completionTime, 5)

    def test_agingPreventsStarvation(self):
        """With aging, a low-priority process waits less behind a stream of important ones."""
        workload = workloadFromText("LOW:0:20:9; " + "; ".join(f"J{i}:{2 * i}:3:1" for i in range(12)))
        withAging = cpu.simulate(workload, "PRIORITY_P", 2, 2)["processes"][0].waitingTime()
        withoutAging = cpu.simulate(workload, "PRIORITY_P", 2, None)["processes"][0].waitingTime()
        self.assertLess(withAging, withoutAging)

    def test_mlfqFinishesShortJobsFirst(self):
        result = cpu.simulate(workloadFromText("long:0:50; short:1:3"), "MLFQ", 2)
        self.assertLess(result["processes"][1].completionTime, 10)

    def test_contextSwitchCostIsCharged(self):
        workload = workloadFromText("A:0:4; B:0:4")
        withCost = cpu.simulate(workload, "RR", 1, 5, 0.5)["averageWait"]
        withoutCost = cpu.simulate(workload, "RR", 1)["averageWait"]
        self.assertGreater(withCost, withoutCost)

    def test_comparisonShowsWaitingAndTurnaround(self):
        """The project brief asks to evaluate algorithms by waiting time and turnaround time."""
        report = cpu.compareAll()
        self.assertEqual(len(report.splitlines()), len(cpu.METHODS))
        for measure in ("wait", "turnaround", "response", "switches", "throughput"):
            self.assertIn(measure, report)

    def test_programParsing(self):
        self.assertEqual(cpu.parseProgram("cpu:3, io:disk:2, send:box:hi: there")[2][1], ["box", "hi: there"])
        self.assertEqual(cpu.parseProgram("io:disk:2")[0][0], "cpu")
        for badProgram in ["", "cpu:0", "cpu:x", "gpu:3", "io:disk", "send:box"]:
            with self.assertRaises(ValueError):
                cpu.parseProgram(badProgram)

    def test_friendlyAlgorithmNames(self):
        self.assertEqual(cpu.SchedulingPolicy("Take turns (round robin)").name, "RR")
        with self.assertRaises(ValueError):
            cpu.SchedulingPolicy("fastest")

    def test_quantumFitsEightyPercentOfBursts(self):
        self.assertEqual(cpu.chooseQuantum([1, 1, 2, 2, 3, 3, 3, 4, 4, 30]), 4)

    def test_aiTrainsAndPredicts(self):
        advisor = cpu.SchedulingAdvisor(1200)
        advisor.train()
        self.assertIn("Ready", advisor.status)
        scores = advisor.predict([2, 3, 40, 2], [5] * 4, [0, 1, 2, 3], 2)
        self.assertIn(min(scores, key=scores.get), cpu.METHODS)


class LiveSchedulerTests(unittest.TestCase):
    def makeScheduler(self, **settings):
        settings.setdefault("timeUnitSeconds", 0.005)
        scheduler = cpu.LiveCpuScheduler(**settings)
        scheduler.start()
        self.addCleanup(scheduler.stop)
        return scheduler

    def test_allFinishAndOwnerIsTold(self):
        scheduler = self.makeScheduler(cpuCount=1)
        for number in range(5):
            scheduler.createProcess(f"job{number}", 4, ownerId="layan")
        self.assertTrue(scheduler.waitUntilAllFinished(5))
        messages = []
        while True:
            message = scheduler.ipcManager.receive("layan", "inbox:layan")
            if message is None:
                break
            messages.append(message["message"])
        self.assertEqual(len(messages), 5)

    def test_neverMoreRunningThanCores(self):
        scheduler = self.makeScheduler(cpuCount=2)
        for number in range(6):
            scheduler.createProcess(f"job{number}", 8)
        mostRunning = 0
        while scheduler.liveCount:
            running = sum(1 for row in scheduler.processRows() if row["state"].startswith("Running"))
            mostRunning = max(mostRunning, running)
            time.sleep(0.002)
        self.assertEqual(mostRunning, 2)

    def test_twoCoresAreFaster(self):
        durations = []
        for cpuCount in (1, 2):
            scheduler = self.makeScheduler(algorithmName="FCFS", cpuCount=cpuCount)
            started = time.time()
            for number in range(4):
                scheduler.createProcess(f"job{number}", 10)
            scheduler.waitUntilAllFinished(5)
            durations.append(time.time() - started)
        self.assertLess(durations[1], durations[0] * 0.75)

    def test_killingARunningProcessIsImmediate(self):
        scheduler = self.makeScheduler(algorithmName="FCFS", cpuCount=1)
        processId = scheduler.createProcess("long", 10000)
        time.sleep(0.03)
        started = time.time()
        scheduler.killProcess(processId)
        self.assertTrue(scheduler.waitUntilAllFinished(1))
        self.assertLess(time.time() - started, 0.2)

    def test_ioFreesTheCpu(self):
        """While one process waits for I/O, another one uses the CPU (CPU-I/O burst cycle)."""
        scheduler = self.makeScheduler(algorithmName="FCFS", cpuCount=1)
        reader = scheduler.createProcess("reader", programText="cpu:1, io:disk:20, cpu:1")
        compute = scheduler.createProcess("compute", 5)
        self.assertTrue(waitFor(lambda: scheduler.getProcess(compute).state == cpu.TERMINATED))
        self.assertNotEqual(scheduler.getProcess(reader).state, cpu.TERMINATED)
        scheduler.waitUntilAllFinished(3)
        self.assertGreaterEqual(scheduler.getProcess(reader).blockedTime, 18)

    def test_killingAWaitingProcess(self):
        scheduler = self.makeScheduler(cpuCount=1)
        slow = scheduler.createProcess("slow", programText="cpu:1, io:disk:500")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(slow).state == cpu.WAITING))
        self.assertIn("while waiting", scheduler.killProcess(slow))

    def test_errorsAreReportedAndTheAppContinues(self):
        scheduler = self.makeScheduler(cpuCount=1)
        processId = scheduler.createProcess("broken", programText="cpu:1, io:scanner:3, cpu:1, spawn:Nope, cpu:1", ownerId="layan")
        scheduler.waitUntilAllFinished(3)
        process = scheduler.getProcess(processId)
        self.assertEqual((process.errorCount, process.killed), (2, False))

    def test_burstPredictionIsAnExponentialAverage(self):
        """tau(next) = 0.5 * actual + 0.5 * tau(old): 8 -> 5 -> 3.5"""
        scheduler = self.makeScheduler(cpuCount=1, smoothingFactor=0.5)
        processId = scheduler.createProcess("learner", programText="cpu:8, io:disk:1, cpu:2, io:disk:1, cpu:2")
        scheduler.waitUntilAllFinished(3)
        self.assertAlmostEqual(scheduler.getProcess(processId).predictedBurst, 3.5)

    def test_admissionHookCanRefuse(self):
        scheduler = self.makeScheduler(cpuCount=1)
        def refuseHugeProcesses(process):
            if process.burstTime > 100:
                raise MemoryError("Not enough memory.")
        scheduler.admissionHooks.append(refuseHugeProcesses)
        with self.assertRaises(MemoryError):
            scheduler.createProcess("huge", 500)
        self.assertEqual((scheduler.processRows(), scheduler.liveCount), ([], 0))

    def test_receiveBlocksUntilAMessageArrives(self):
        scheduler = self.makeScheduler(cpuCount=1)
        reader = scheduler.createProcess("reader", programText="cpu:1, recv:chat, cpu:1", ownerId="layan")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(reader).state == cpu.WAITING))
        scheduler.createProcess("sender", programText="cpu:1, send:chat:hello: world", ownerId="layan")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(reader).state == cpu.TERMINATED))
        self.assertEqual(scheduler.getProcess(reader).lastMessage, "hello: world")

    def test_fullMailboxBlocksTheSender(self):
        mailboxes = cpu.IpcManager(capacity=1)
        scheduler = self.makeScheduler(cpuCount=1, ipcManager=mailboxes)
        sender = scheduler.createProcess("sender", programText="cpu:1, send:box:a, send:box:b, cpu:1", ownerId="layan")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(sender).state == cpu.WAITING and scheduler.getProcess(sender).stepIndex == 2))
        self.assertEqual(mailboxes.receive("layan", "box")["message"], "a")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(sender).state == cpu.TERMINATED))

    def test_teammateStepCanWaitAndWake(self):
        heldBy = []
        def memoryStep(process, words):
            if not heldBy:
                heldBy.append(process.processId)
                return "wait"
            return "done"
        cpu.registerStepHandler("memtest", memoryStep)
        scheduler = self.makeScheduler(cpuCount=1)
        processId = scheduler.createProcess("hog", programText="cpu:1, memtest:alloc:200, cpu:1")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(processId).state == cpu.WAITING))
        self.assertTrue(scheduler.wakeProcess(processId, retryStep=True))
        self.assertTrue(waitFor(lambda: scheduler.getProcess(processId).state == cpu.TERMINATED))

    def test_spawnCreatesChildren(self):
        scheduler = self.makeScheduler(cpuCount=2)
        parent = scheduler.createProcess("Installer", programText="cpu:1, spawn:Calculator, spawn:helper:3, cpu:1")
        self.assertTrue(scheduler.waitUntilAllFinished(3))
        children = sorted(p.processName for p in scheduler.processTable.values() if p.parentProcessId == parent)
        self.assertEqual(children, ["Calculator", "helper"])

    def test_forkBombIsContained(self):
        scheduler = self.makeScheduler(cpuCount=2, maxProcessesPerUser=20)
        scheduler.createProcess("Fork bomb", programText=cpu.getAppProgram("Fork bomb"), ownerId="mallory")
        time.sleep(0.4)
        self.assertLessEqual(scheduler.getStatus()["appsPerUser"].get("mallory", 0), 20)
        innocent = scheduler.createProcess("innocent", 3, ownerId="layan")
        self.assertTrue(waitFor(lambda: scheduler.getProcess(innocent).state == cpu.TERMINATED))
        with scheduler.lock:
            for processId, process in list(scheduler.processTable.items()):
                if process.state != cpu.TERMINATED:
                    scheduler.killProcess(processId)
        self.assertTrue(scheduler.waitUntilAllFinished(3))

    def test_srtfArrivalPreemptsTheRunningProcess(self):
        scheduler = self.makeScheduler(algorithmName="SRTF", cpuCount=1)
        longJob = scheduler.createProcess("long", 300)
        time.sleep(0.05)
        shortJob = scheduler.createProcess("short", 2)
        self.assertTrue(waitFor(lambda: scheduler.getProcess(shortJob).state == cpu.TERMINATED, 1))
        self.assertLess(scheduler.getProcess(shortJob).responseTime(), 2)
        self.assertNotEqual(scheduler.getProcess(longJob).state, cpu.TERMINATED)

    def test_autoModeFollowsTheAdvisor(self):
        class AdvisorThatPrefersSjf:
            def predict(self, *arguments):
                return {name: 1.0 if name == "SJF" else 1.5 for name in cpu.METHODS}
            def startTraining(self):
                pass
        scheduler = self.makeScheduler(algorithmName="AUTO", cpuCount=1, advisor=AdvisorThatPrefersSjf())
        for number in range(4):
            scheduler.createProcess(f"job{number}", 400)
        self.assertTrue(waitFor(lambda: scheduler.policy.name == "SJF", 4))
        self.assertTrue(scheduler.autoMode and scheduler.getStatus()["decisions"])

    def test_repeatedWarningsAreThrottled(self):
        scheduler = cpu.LiveCpuScheduler(timeUnitSeconds=0.005)
        for _ in range(50):
            scheduler.logEvent("same", "warning", None, "flood")
        self.assertEqual(len(scheduler.events), 1)

    def test_stopEndsEveryThread(self):
        scheduler = cpu.LiveCpuScheduler(timeUnitSeconds=0.005)
        scheduler.start()
        for number in range(3):
            scheduler.createProcess(f"job{number}", 500)
        time.sleep(0.02)
        started = time.time()
        scheduler.stop()
        self.assertLess(time.time() - started, 1.5)
        self.assertTrue(all(not thread.is_alive() for thread in scheduler.threads))


class MessageTests(unittest.TestCase):
    def test_onlyTheOwnerReadsAndCapacityIsBounded(self):
        mailboxes = cpu.IpcManager(capacity=2)
        mailboxes.send("bob", "box", "hi", "alice")
        with self.assertRaises(PermissionError):
            mailboxes.receive("bob", "box")
        self.assertTrue(mailboxes.send("bob", "box", 2, "alice"))
        self.assertFalse(mailboxes.send("bob", "box", 3, "alice"))
        self.assertEqual(mailboxes.receive("alice", "box")["message"], "hi")

    def test_manyProducersAndConsumersLoseNothing(self):
        """Bounded buffer: 4 producer threads and 2 consumer threads, no message lost or repeated."""
        mailboxes = cpu.IpcManager(capacity=4)
        received = []
        def producer(number):
            for index in range(300):
                while not mailboxes.send(f"p{number}", "jobs", (number, index), "consumer"):
                    time.sleep(0)
        def consumer():
            idleChecks = 0
            while idleChecks < 200:
                message = mailboxes.receive("consumer", "jobs")
                if message is None:
                    idleChecks += 1
                    time.sleep(0.001)
                else:
                    idleChecks = 0
                    received.append(message["message"])
        threads = [threading.Thread(target=producer, args=(number,)) for number in range(4)]
        threads += [threading.Thread(target=consumer) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(len(received), 1200)
        self.assertEqual(len(set(received)), 1200)


if __name__ == "__main__":
    unittest.main()
