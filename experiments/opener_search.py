# opener_search.py
#
# Finds the best opening guess for the v2 solver.
#
# For each candidate opener, runs the v2 expected-guesses search on
# every turn-2 state that opener can produce, then walks the
# resulting decision tree to get the exact average number of
# guesses (and the distribution) over every answer in answers.txt.
#
# Candidates: the top openers by entropy and by expected remaining
# answers over the full answer list, plus a few well-known openers.
#
# Usage:
#
#     python experiments/opener_search.py [num_candidates] [workers]
#
# Defaults: 60 candidates, 12 worker processes. Results are printed
# as they finish and saved to experiments/opener_results.csv.

import csv
import os
import sys
import time
from multiprocessing import Pool

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(os.path.join(HERE, "..", "solvers"))

from wordler_v2 import ALL_GREEN, WordleEntropyBot


KNOWN_OPENERS = [
    "salet", "crane", "slate", "trace", "crate", "soare",
    "roate", "raise", "tarse", "reast", "slane", "carte",
]

OUTPUT_PATH = os.path.join(HERE, "opener_results.csv")


def evaluate_opener(opener):
    """
    Return (opener, average guesses, distribution, seconds) for the
    v2 policy opening with this word. distribution[k] is the number
    of answers solved in exactly k guesses.
    """

    start = time.time()

    bot = WordleEntropyBot()

    distribution = np.zeros(16, dtype=np.int64)

    def walk(pool, turn, guess):

        for pattern, sub in bot._partition(pool, guess):

            if pattern == ALL_GREEN:
                distribution[turn] += len(sub)
                continue

            if len(sub) == 1:
                distribution[turn + 1] += 1
                continue

            _, next_guess = bot._best(sub)
            walk(sub, turn + 1, next_guess)

    walk(bot._pool, 1, bot._guess_index[opener])

    total = len(bot.answers)
    average = (distribution * np.arange(16)).sum() / total

    # Each worker keeps its own memo; drop it between openers so
    # memory doesn't grow without bound (states rarely repeat across
    # different openers anyway).
    WordleEntropyBot._memo.clear()

    return opener, average, distribution, time.time() - start


def candidate_openers(count):

    bot = WordleEntropyBot()

    entropy, sum_squared = bot._split_stats(bot._pool)

    by_entropy = np.argsort(-entropy)[:count]
    by_remaining = np.argsort(sum_squared)[:count // 2]

    words = [bot.guesses[i] for i in by_entropy]
    words += [bot.guesses[i] for i in by_remaining]
    words += KNOWN_OPENERS

    return list(dict.fromkeys(words))


def main():

    count = int(sys.argv[1]) if len(sys.argv) > 1 else 60
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 12

    candidates = candidate_openers(count)

    print("Evaluating", len(candidates), "openers with", workers, "workers")
    print()

    results = []
    start = time.time()

    with Pool(workers) as pool:

        for opener, average, dist, seconds in pool.imap_unordered(
            evaluate_opener, candidates
        ):

            results.append((average, opener, dist))

            print(
                "{:3d}/{}  {}  avg={:.4f}  max={}  6+={}  ({:.0f}s)".format(
                    len(results),
                    len(candidates),
                    opener,
                    average,
                    np.flatnonzero(dist).max(),
                    dist[6:].sum(),
                    seconds,
                ),
                flush=True,
            )

    results.sort()

    with open(OUTPUT_PATH, "w", newline="") as f:

        writer = csv.writer(f)
        writer.writerow(["opener", "avg_guesses", "max_guesses"] +
                        ["solved_in_{}".format(k) for k in range(1, 8)])

        for average, opener, dist in results:
            writer.writerow(
                [opener, round(average, 4), np.flatnonzero(dist).max()]
                + [int(x) for x in dist[1:8]]
            )

    print()
    print("TOP 15")

    for average, opener, dist in results[:15]:
        print(
            "  {}  avg={:.4f}  max={}  dist={}".format(
                opener, average, np.flatnonzero(dist).max(),
                [int(x) for x in dist[1:8]]
            )
        )

    print()
    print("Total time: {:.0f}s. Saved to {}".format(time.time() - start, OUTPUT_PATH))


if __name__ == "__main__":
    main()
