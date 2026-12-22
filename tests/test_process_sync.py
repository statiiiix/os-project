"""Run with:  python3 -m unittest discover -s tests -v"""
import unittest

from process_sync import (DeadlockAdvisor, EventLog, WaitForGraph, run_dining_philosophers,
                          run_producer_consumer, run_race_demo, run_readers_writers)
from process_sync.ai_advisor import LogisticRegression


class RaceTests(unittest.TestCase):
    def test_lock_prevents_lost_updates(self):
        r = run_race_demo(threads=4, increments=500, use_lock=True)
        self.assertEqual(r.actual, 2000)
        self.assertTrue(r.consistent)

    def test_no_lock_loses_updates(self):
        r = run_race_demo(threads=4, increments=500, use_lock=False)
        self.assertGreater(r.lost_updates, 0)


class ProducerConsumerTests(unittest.TestCase):
    def test_every_item_consumed_exactly_once(self):
        r = run_producer_consumer(producers=3, consumers=2, items_per_producer=30,
                                  buffer_size=4, produce_time=0, consume_time=0)
        self.assertEqual(r.consumed, 90)
        self.assertEqual(r.duplicates, 0)
        self.assertEqual(r.missing, 0)
        self.assertLessEqual(r.max_occupancy, 4)

    def test_events_logged(self):
        log = EventLog()
        run_producer_consumer(1, 1, 5, 2, 0, 0, log=log)
        actions = [e.action for e in log.events()]
        self.assertEqual(actions.count("produce"), 5)
        self.assertEqual(actions.count("consume"), 5)


class ReadersWritersTests(unittest.TestCase):
    def test_rwlock_is_consistent_and_allows_parallel_reads(self):
        r = run_readers_writers(readers=4, writers=2, ops_per_thread=8, use_lock=True, seed=3)
        self.assertTrue(r.consistent)
        self.assertEqual(r.writes, 16)
        self.assertGreater(r.max_concurrent_readers, 1)

    def test_no_lock_is_inconsistent(self):
        r = run_readers_writers(readers=4, writers=2, ops_per_thread=8, use_lock=False, seed=3)
        self.assertFalse(r.consistent)


class DiningTests(unittest.TestCase):
    def test_naive_deadlocks_and_is_detected(self):
        r = run_dining_philosophers(5, 3, "naive", think_time=0, grab_delay=0.05, seed=1)
        self.assertTrue(r.deadlocked)
        self.assertIn("waits for", r.deadlock_cycle)

    def test_prevention_strategies_finish(self):
        for strategy in ("ordered", "waiter"):
            r = run_dining_philosophers(5, 3, strategy, think_time=0, grab_delay=0.02, seed=1)
            self.assertFalse(r.deadlocked, strategy)
            self.assertTrue(r.completed, strategy)

    def test_invalid_strategy(self):
        with self.assertRaises(ValueError):
            run_dining_philosophers(strategy="nope")


class WaitForGraphTests(unittest.TestCase):
    def test_cycle_detection(self):
        g = WaitForGraph()
        g.acquired("A", "r1")
        g.acquired("B", "r2")
        g.waiting("A", "r2")
        self.assertIsNone(g.find_cycle())
        g.waiting("B", "r1")
        self.assertEqual(len(g.find_cycle()), 2)
        g.stop_waiting("B")
        self.assertIsNone(g.find_cycle())


class AdvisorTests(unittest.TestCase):
    def test_logistic_regression_learns_threshold(self):
        X = [[float(i)] for i in range(20)]
        y = [1 if i >= 10 else 0 for i in range(20)]
        model = LogisticRegression().fit(X, y, epochs=500)
        self.assertEqual(model.accuracy(X, y), 1.0)

    def test_saved_model_ranks_risk_sensibly(self):
        advisor = DeadlockAdvisor.load()
        low = advisor.predict_risk(5, 3, think_time=0.02, eat_time=0.005, grab_delay=0.0)
        high = advisor.predict_risk(5, 3, think_time=0.002, eat_time=0.005, grab_delay=0.03)
        self.assertLess(low, high)
        self.assertEqual(advisor.recommend(5, 3, 0.002, 0.005, 0.03).strategy, "ordered")


if __name__ == "__main__":
    unittest.main()
