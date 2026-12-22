"""Command-line demo:  python3 -m process_sync <command> [options]

Commands
  race     shared counter with and without a lock
  pc       producer-consumer bounded buffer
  rw       readers-writers with and without an RW-lock
  dining   dining philosophers (naive / ordered / waiter)
  advise   AI deadlock-risk prediction + recommendation (and verify it)
  train    retrain the AI model from fresh simulation runs
  all      run every demo (for presentations)
  demo     guided, live, colored walkthrough for presenting to the TA
"""
from __future__ import annotations

import argparse
import sys

from .ai_advisor import DEFAULT_MODEL_PATH, DeadlockAdvisor
from .dining import STRATEGIES, run_dining_philosophers
from .monitor import EventLog
from .producer_consumer import run_producer_consumer
from .race import run_race_demo
from .readers_writers import run_readers_writers


def _header(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(0, 60 - len(title)))


def _show_log(log: EventLog, args) -> None:
    if args.verbose:
        print("  --- event log (first 40) ---")
        print("  " + log.dump(limit=40).replace("\n", "\n  "))


def cmd_race(args) -> None:
    _header("Race condition: shared counter")
    for use_lock in (False, True):
        print(run_race_demo(args.threads, args.increments, use_lock).summary())


def cmd_pc(args) -> None:
    _header("Producer-Consumer (semaphores + mutex)")
    log = EventLog()
    print(run_producer_consumer(args.producers, args.consumers, args.items,
                                args.buffer, log=log).summary())
    _show_log(log, args)


def cmd_rw(args) -> None:
    _header("Readers-Writers (writer-preferring RW-lock)")
    for use_lock in (False, True):
        log = EventLog()
        print(run_readers_writers(args.readers, args.writers, args.ops,
                                  use_lock=use_lock, seed=args.seed, log=log).summary())
    _show_log(log, args)


def cmd_dining(args) -> None:
    _header("Dining Philosophers: deadlock detection & prevention")
    strategies = STRATEGIES if args.strategy == "all" else (args.strategy,)
    for s in strategies:
        log = EventLog()
        print(run_dining_philosophers(args.n, args.meals, s, args.think, args.eat,
                                      args.grab, seed=args.seed, log=log).summary())
    _show_log(log, args)


def cmd_advise(args) -> None:
    _header("AI deadlock advisor")
    advisor = DeadlockAdvisor.load_or_train()
    meta = advisor.meta
    if meta.get("test_accuracy") is not None:
        print(f"model: logistic regression on {meta['samples']} simulated runs, "
              f"test accuracy {meta['test_accuracy']:.0%}")
    cfg = dict(philosophers=args.n, meals=args.meals, think_time=args.think,
               eat_time=args.eat, grab_delay=args.grab)
    rec = advisor.recommend(**cfg)
    print(f"workload: {cfg}")
    print(rec.summary())
    if args.verify:
        print("\nverifying by running the simulation:")
        print(run_dining_philosophers(strategy="naive", seed=args.seed, **cfg).summary())
        print(run_dining_philosophers(strategy=rec.strategy, seed=args.seed, **cfg).summary())


def cmd_train(args) -> None:
    _header("Training AI deadlock model")

    def progress(i: int, n: int) -> None:
        print(f"\r  simulated run {i}/{n}", end="", flush=True)

    advisor = DeadlockAdvisor.train(samples=args.samples, seed=args.seed, progress=progress)
    path = advisor.save(DEFAULT_MODEL_PATH)
    m = advisor.meta
    print(f"\n  deadlock rate in data: {m['deadlock_rate']:.0%}, "
          f"train accuracy {m['train_accuracy']:.0%}, test accuracy {m['test_accuracy']:.0%}")
    print(f"  saved to {path}")


def cmd_all(args) -> None:
    for fn in (cmd_race, cmd_pc, cmd_rw, cmd_dining, cmd_advise):
        fn(args)


def cmd_demo(args) -> None:
    from .showcase import run_showcase
    run_showcase(pause=not args.no_pause)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python3 -m process_sync",
                                description="Process synchronization simulations")
    p.add_argument("command", choices=["race", "pc", "rw", "dining", "advise", "train", "all", "demo"])
    p.add_argument("-v", "--verbose", action="store_true", help="print the event log")
    p.add_argument("--seed", type=int, default=1)
    g = p.add_argument_group("race")
    g.add_argument("--threads", type=int, default=4)
    g.add_argument("--increments", type=int, default=1000)
    g = p.add_argument_group("producer-consumer")
    g.add_argument("--producers", type=int, default=2)
    g.add_argument("--consumers", type=int, default=2)
    g.add_argument("--items", type=int, default=20, help="items per producer")
    g.add_argument("--buffer", type=int, default=5, help="buffer capacity")
    g = p.add_argument_group("readers-writers")
    g.add_argument("--readers", type=int, default=4)
    g.add_argument("--writers", type=int, default=2)
    g.add_argument("--ops", type=int, default=10, help="operations per thread")
    g = p.add_argument_group("dining philosophers / advisor")
    g.add_argument("--strategy", choices=STRATEGIES + ("all",), default="all")
    g.add_argument("--n", type=int, default=5, help="number of philosophers")
    g.add_argument("--meals", type=int, default=3)
    g.add_argument("--think", type=float, default=0.005, help="max think time (s)")
    g.add_argument("--eat", type=float, default=0.01, help="eat time (s)")
    g.add_argument("--grab", type=float, default=0.02, help="delay between forks (s)")
    g.add_argument("--verify", action="store_true", help="advise: run simulation to check")
    g.add_argument("--samples", type=int, default=120, help="train: simulated runs")
    p.add_argument("--no-pause", action="store_true", help="demo: do not wait for Enter")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        {"race": cmd_race, "pc": cmd_pc, "rw": cmd_rw, "dining": cmd_dining,
         "advise": cmd_advise, "train": cmd_train, "all": cmd_all, "demo": cmd_demo}[args.command](args)
    except ValueError as exc:            # invalid parameters: report, don't crash
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
