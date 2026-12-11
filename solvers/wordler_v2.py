# wordle_entropy_bot.py
#
# Search-based Wordle solver, guided by entropy.
#
# Each guess is chosen to minimize the EXPECTED NUMBER OF GUESSES
# needed to finish the game, computed exactly by a memoized
# recursive search:
#
#     cost(pool) = 1 + sum over feedback buckets b (except all-green)
#                      of  |b| / |pool| * cost(b)
#
# Searching every legal guess at every node would be far too slow,
# so entropy is used to shortlist candidates:
#
#     H(G) = -sum(p_i * log2(p_i)),  p_i = bucket_size_i / pool_size
#
# At each state only the top SEARCH_WIDTH guesses by entropy, plus
# the top SEARCH_WIDTH remaining answers (which can win outright),
# are searched in full. Entropy alone is a good proxy, but it
# ignores how easy the resulting buckets are to finish off; the
# search measures that directly.
#
# Speed comes from two things:
#   1. A precomputed feedback matrix: the pattern for every
#      (answer, guess) pair, encoded as one byte (base 3, 0..242).
#      Built once with numpy and cached in data/ on disk.
#   2. Memoization shared across every bot instance: the policy is
#      deterministic, so a given set of remaining answers always
#      gets the same guess. An evaluation over all answers only
#      ever solves each distinct state once.

import hashlib
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "..", "data")

# Allow us to import wordle.py
sys.path.append(os.path.join(HERE, "..", "wordle"))

from wordle import Wordle


# How many entropy-ranked candidates to search in full at each state.
# Larger = better play, slower first evaluation.
SEARCH_WIDTH = 10

ALL_GREEN = 242


def load_words(filename):
    """
    Load five-letter words from a text file.
    """

    words = []

    with open(filename, "r") as file:

        for line in file:

            word = line.strip().lower()

            if len(word) == 5:
                words.append(word)

    return words


def build_pattern_matrix(answers, guesses):
    """
    Return a (len(answers), len(guesses)) uint8 matrix whose entry
    [a, g] is the feedback guess g gets against answer a, encoded
    as sum(digit_i * 3^(4-i)) with 0 = gray, 1 = yellow, 2 = green.

    Repeated letters follow the real Wordle rules: greens are
    assigned first, then yellows left to right, each consuming one
    unmatched copy of the letter in the answer.
    """

    G = np.array([[ord(c) for c in w] for w in guesses], dtype=np.uint8)
    A = np.array([[ord(c) for c in w] for w in answers], dtype=np.uint8)

    powers = np.array([81, 27, 9, 3, 1], dtype=np.uint16)
    out = np.empty((len(A), len(G)), dtype=np.uint8)

    chunk = 1000

    for start in range(0, len(G), chunk):

        g = G[None, start:start + chunk, :]     # (1, g, 5)
        a = A[:, None, :]                       # (a, 1, 5)

        green = g == a                          # (a, g, 5)
        code = green.astype(np.uint16) * 2

        for i in range(5):

            letter = g[:, :, i:i + 1]           # (1, g, 1)

            # Copies of this letter in the answer not already
            # matched by a green.
            available = ((a == letter) & ~green).sum(-1)

            # Copies of this letter earlier in the guess that were
            # not green, and so have already claimed a yellow.
            used = np.zeros_like(available)

            for j in range(i):
                used += (g[:, :, j] == g[:, :, i]) & ~green[:, :, j]

            code[:, :, i] += ~green[:, :, i] & (available > used)

        out[:, start:start + chunk] = (code * powers).sum(-1)

    return out


def encode_pattern(feedback):

    value = 0

    for digit in feedback:
        value = value * 3 + int(digit)

    return value


class WordleEntropyBot:

    # Shared across all instances: word lists, matrix, search memo.
    _shared = None
    _memo = {}

    @classmethod
    def _load_shared(cls):

        if cls._shared is not None:
            return cls._shared

        answers = load_words(os.path.join(DATA_DIR, "answers.txt"))
        guesses = load_words(os.path.join(DATA_DIR, "guesses.txt"))

        # Make sure every possible answer is also available
        # as a guess.
        guesses = list(dict.fromkeys(guesses + answers))

        guess_index = {word: i for i, word in enumerate(guesses)}

        # Cache the matrix on disk, keyed by the word lists so a
        # change to either list rebuilds it.
        digest = hashlib.sha1(
            ("\n".join(answers) + "|" + "\n".join(guesses)).encode()
        ).hexdigest()[:12]

        cache_path = os.path.join(
            DATA_DIR,
            "pattern_matrix_{}.npy".format(digest)
        )

        if os.path.exists(cache_path):
            matrix = np.load(cache_path)
        else:
            matrix = build_pattern_matrix(answers, guesses)
            np.save(cache_path, matrix)

        # k*log2(k) - (k-1)*log2(k-1), used to sum c*log2(c) over
        # buckets from sorted runs (see _split_stats).
        k = np.arange(len(answers) + 2, dtype=np.float64)
        klogk = np.zeros_like(k)
        klogk[1:] = k[1:] * np.log2(k[1:])
        log_step = np.zeros_like(k)
        log_step[1:] = klogk[1:] - klogk[:-1]

        cls._shared = {
            "answers": answers,
            "guesses": guesses,
            "guess_index": guess_index,
            "answer_index": {word: i for i, word in enumerate(answers)},
            # guess index of each answer
            "answer_guess": np.array([guess_index[w] for w in answers]),
            "matrix": matrix,
            "log_step": log_step,
        }

        return cls._shared

    def __init__(self):

        shared = self._load_shared()

        self.answers = shared["answers"]
        self.guesses = shared["guesses"]

        self._guess_index = shared["guess_index"]
        self._answer_index = shared["answer_index"]
        self._answer_guess = shared["answer_guess"]
        self._matrix = shared["matrix"]
        self._log_step = shared["log_step"]

        # Indices (into self.answers) of the answers still possible,
        # always kept sorted.
        self._pool = np.arange(len(self.answers))

        self.turns_used = 0

        self.opening_guess = "salet"

    # ----------------------------------------------------------
    # State
    # ----------------------------------------------------------

    @property
    def possible_answers(self):
        """
        The current list of possible answers.
        """

        return [self.answers[i] for i in self._pool]

    @possible_answers.setter
    def possible_answers(self, words):

        self._pool = np.array(
            sorted(self._answer_index[w] for w in words),
            dtype=np.int64
        )

    def get_possible_answers(self):

        return self.possible_answers

    def update(self, guess, feedback):
        """
        Remove answers that are inconsistent with the feedback.
        """

        code = encode_pattern(feedback)

        g = self._guess_index.get(guess)

        if g is not None:
            patterns = self._matrix[self._pool, g]
        else:
            patterns = np.array([
                encode_pattern(self.get_feedback_pattern(guess, self.answers[a]))
                for a in self._pool
            ])

        self._pool = self._pool[patterns == code]

        self.turns_used += 1

    # ----------------------------------------------------------
    # Scoring
    # ----------------------------------------------------------

    def _split_stats(self, pool):
        """
        For every legal guess, how it would split pool.

        Returns (entropy, sum_squared) arrays over all guesses,
        where sum_squared = sum(bucket_size^2), so that
        expected remaining = sum_squared / len(pool).

        Sorts each guess's patterns so equal patterns form runs.
        The k-th element of a run (k = 1, 2, ...) adds
        k*log2(k) - (k-1)*log2(k-1) to sum(c*log2(c)) and 2k-1 to
        sum(c^2); summed over a run of length c these telescope to
        c*log2(c) and c^2. This avoids building a 243-wide
        histogram for every one of the ~15,000 guesses.
        """

        n = len(pool)

        patterns = np.sort(self._matrix[pool], axis=0)      # (n, G)

        rows = np.arange(n, dtype=np.int32)[:, None]

        new_run = np.empty(patterns.shape, dtype=bool)
        new_run[0] = True
        new_run[1:] = patterns[1:] != patterns[:-1]

        run_start = np.maximum.accumulate(
            np.where(new_run, rows, 0),
            axis=0
        )

        k = rows - run_start + 1

        sum_clogc = self._log_step[k].sum(axis=0)
        sum_squared = (2 * k - 1).sum(axis=0)

        entropy = math.log2(n) - sum_clogc / n

        return entropy, sum_squared

    def get_guess_stats(self, guess, pool_key=None):
        """
        Entropy and expected number of remaining answers for one
        guess against the current possible answers.

        pool_key is accepted for backward compatibility and ignored
        (precompute_turn2.py still passes it).
        """

        n = len(self._pool)

        if n <= 1:
            return 0.0, 0.0

        patterns = self._matrix[self._pool, self._guess_index[guess]]

        counts = np.bincount(patterns, minlength=243)
        counts = counts[counts > 0]

        p = counts / n

        entropy = float(-(p * np.log2(p)).sum())
        expected_remaining = float((counts * counts).sum() / n)

        return entropy, expected_remaining

    # ----------------------------------------------------------
    # Search
    # ----------------------------------------------------------

    def _candidates(self, pool):
        """
        Shortlist guesses for pool: the top SEARCH_WIDTH by entropy
        over all legal guesses, then the top SEARCH_WIDTH among the
        remaining answers themselves.

        Ranking: higher entropy, then lower expected remaining,
        then prefer a possible answer, then word-list order.
        """

        entropy, sum_squared = self._split_stats(pool)

        in_pool = np.zeros(len(self.guesses), dtype=bool)
        in_pool[self._answer_guess[pool]] = True

        order = np.lexsort((
            np.arange(len(self.guesses)),
            ~in_pool,
            sum_squared,
            -np.round(entropy, 9),
        ))

        # Guesses that don't split the pool at all are useless
        # unless they might be the answer.
        useful = (entropy > 1e-9) | in_pool

        order = order[useful[order]]

        top = order[:SEARCH_WIDTH]
        top_answers = order[in_pool[order]][:SEARCH_WIDTH]

        return list(dict.fromkeys(list(top) + list(top_answers)))

    def _partition(self, pool, guess):
        """
        Split pool by the feedback guess would get. Returns a list
        of (pattern, sub_pool), sub_pools sorted.
        """

        patterns = self._matrix[pool, guess]

        order = np.argsort(patterns, kind="stable")

        patterns = patterns[order]
        pool = pool[order]

        cuts = np.flatnonzero(patterns[1:] != patterns[:-1]) + 1

        return [
            (int(patterns[s]), np.sort(sub))
            for s, sub in zip(np.r_[0, cuts], np.split(pool, cuts))
        ]

    @staticmethod
    def _lower_bound(size):
        """
        Lowest possible expected guesses for a pool of this size:
        at best, one guess wins 1/size of the time and every other
        answer is found on the very next guess.
        """

        return (2 * size - 1) / size

    def _best(self, pool):
        """
        Return (expected guesses to finish, guess index) for pool,
        counting the guess about to be made. Memoized.
        """

        n = len(pool)

        if n <= 2:
            return self._lower_bound(n), int(self._answer_guess[pool[0]])

        key = pool.tobytes()

        cached = WordleEntropyBot._memo.get(key)

        if cached is not None:
            return cached

        best = (math.inf, None)

        for guess in self._candidates(pool):

            buckets = [
                sub
                for pattern, sub in self._partition(pool, guess)
                if pattern != ALL_GREEN
            ]

            # Start from a lower bound for every bucket and replace
            # each with its exact cost, biggest first, stopping as
            # soon as this guess can't beat the best one so far.
            buckets.sort(key=len, reverse=True)

            cost = 1 + sum(len(b) * self._lower_bound(len(b)) for b in buckets) / n

            for sub in buckets:

                if cost >= best[0] - 1e-12:
                    break

                exact = self._best(sub)[0]
                cost += len(sub) * (exact - self._lower_bound(len(sub))) / n

            if cost < best[0] - 1e-12:
                best = (cost, int(guess))

        WordleEntropyBot._memo[key] = best

        return best

    def choose_guess(self):
        """
        Choose the guess that minimizes the expected number of
        guesses to finish (see the module comment).

        Turn 1 always plays the fixed opener, since the full answer
        pool is identical at the start of every game.

        If only one answer remains, simply play it.
        """

        if len(self._pool) == 0:
            return None

        if len(self._pool) == 1:
            return self.answers[self._pool[0]]

        if self.turns_used == 0:
            return self.opening_guess

        _, guess = self._best(self._pool)

        return self.guesses[guess]

    def get_feedback_pattern(self, guess, answer):
        """
        Return Wordle feedback as:

            0 = gray
            1 = yellow
            2 = green

        The two-pass procedure correctly handles repeated letters.
        """

        result = [0, 0, 0, 0, 0]

        answer_letters = list(answer)

        # First pass: greens
        for i in range(5):

            if guess[i] == answer[i]:

                result[i] = 2
                answer_letters[i] = None

        # Second pass: yellows
        for i in range(5):

            if result[i] == 0:

                if guess[i] in answer_letters:

                    result[i] = 1

                    index = answer_letters.index(
                        guess[i]
                    )

                    answer_letters[index] = None

        return tuple(result)


if __name__ == "__main__":

    bot = WordleEntropyBot()

    print("================================")
    print("WORDLE ENTROPY BOT")
    print("================================")
    print()

    print("This solver chooses guesses using Shannon entropy.")
    print()
    print("Enter feedback using:")
    print("G = Green")
    print("Y = Yellow")
    print("B = Gray")
    print()
    print("Example: GBBYB")
    print()

    for turn in range(6):

        guess = bot.choose_guess()

        print("Recommended guess:", guess)

        print(
            "Possible answers remaining:",
            len(bot.possible_answers)
        )

        if guess is not None and bot.turns_used > 0:
            entropy, _ = bot.get_guess_stats(guess)
            print(
                "Information entropy:",
                round(entropy, 4),
                "bits"
            )

        print()

        feedback_string = input(
            "Enter feedback: "
        ).strip().upper()

        if len(feedback_string) != 5:

            print(
                "Feedback must contain exactly 5 characters."
            )

            print()
            continue

        feedback = []

        valid_feedback = True

        for character in feedback_string:

            if character == "G":

                feedback.append(2)

            elif character == "Y":

                feedback.append(1)

            elif character == "B":

                feedback.append(0)

            else:

                valid_feedback = False

        if not valid_feedback:

            print("Use only G, Y, and B.")
            print()
            continue

        # Check whether the word was correct
        if feedback == [2, 2, 2, 2, 2]:

            print()
            print("The entropy bot solved the Wordle!")
            print("Answer:", guess)

            break

        bot.update(
            guess,
            feedback
        )

        print()

        if len(bot.possible_answers) == 0:

            print("No possible answers remain.")
            print("There may be an error in the feedback.")

            break

        print(
            "Possible answers remaining:",
            len(bot.possible_answers)
        )

        print()