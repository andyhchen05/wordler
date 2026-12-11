# Wordler

A Python Wordle solver that uses information theory and search to pick its guesses.

The project started as a letter-frequency solver (v1) and is now a search-based solver (v2). For each guess, v2 picks the word that minimizes the expected number of guesses needed to finish the game.

## Results

Evaluated against all 3,209 words in `data/answers.txt`, always opening with `tarse`:

| Solver | Avg guesses | Solved | Max guesses |
|---|---|---|---|
| v2 (expected-guesses search) | **3.5569** | 100% | 6 |

Guess distribution for v2:

| Guesses | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|
| Games | 68 | 1,465 | 1,503 | 167 | 6 |

A full evaluation takes about 15–25 seconds.

## How v2 works

1. **Feedback matrix.** The bot precomputes the feedback pattern for every (answer, guess) pair. That's about 48 million pairs, each stored as a single byte from 0 to 242. Numpy builds the matrix once and caches it in `data/pattern_matrix_<hash>.npy`. Filtering answers and scoring guesses then become array lookups instead of repeated string comparisons.
2. **Entropy shortlist.** For the current set of possible answers, the bot scores every legal guess by Shannon entropy, `H = -Σ p·log2(p)`. It keeps the top guesses overall plus the top guesses that could themselves be the answer.
3. **Expected-guesses search.** Each shortlisted guess is scored by the exact expected number of guesses needed to finish:

   ```
   cost(pool) = 1 + Σ over feedback buckets b (except all-green) of |b|/|pool| · cost(b)
   ```

   The search recurses into each bucket and abandons a guess early once it can't beat the best one found so far. Entropy measures only how well a guess splits the field. The search also measures how easy the resulting groups are to finish off.
4. **Memoization.** The bot always makes the same choice for the same set of remaining answers, so each decision is cached and shared across games. An evaluation solves each distinct state only once.

`SEARCH_WIDTH` in `solvers/wordler_v2.py` sets how many candidates are searched at each state. A higher value plays slightly better but runs slower. With the `salet` opener, 10 gives 3.5647, 20 gives 3.5644, and 40 gives 3.5628.

### Choosing the opener

`experiments/opener_search.py` runs the full v2 search from each of 112 candidate openers: the top words by entropy, the words that leave the fewest expected remaining answers, and well-known openers. `tarse` came out best for this answer list:

| Opener | Avg guesses | 6-guess games |
|---|---|---|
| **tarse** | **3.5569** | 6 |
| salet | 3.5647 | 8 |
| caret | 3.5665 | 3 |
| trace | 3.5762 | 7 |
| slate | 3.5784 | 12 |
| crane | 3.5815 | 7 |
| soare | 3.6167 | 13 |

Full results are in `experiments/opener_results.csv`. Re-running the search takes about 7 minutes:

```bash
python experiments/opener_search.py
```

## Usage

Requires Python 3 and numpy.

```bash
pip install numpy
```

**Play interactively.** The bot suggests a guess, and you enter the colors Wordle showed (`G` = green, `Y` = yellow, `B` = gray), e.g. `BYBBG`:

```bash
python solvers/wordler_v2.py
```

**Evaluate against every answer:**

```bash
python experiments/evaluator_v2.py
```

The first run builds the feedback matrix, which takes about 10 seconds. Later runs load it from disk.

## Project structure

```
wordler/
├── data/
│   ├── answers.txt            # possible answers (3,209 words)
│   ├── guesses.txt            # extra legal guesses
│   ├── letter_frequency.py    # letter / positional frequency analysis and charts
│   ├── compare_frequency.py   # compares frequency-scoring variants
│   └── scraper.py             # re-downloads answers.txt
├── solvers/
│   ├── wordler_v1.py          # v1: letter + positional frequency solver
│   └── wordler_v2.py          # v2: entropy-guided expected-guesses search
├── experiments/
│   ├── evaluate.py            # evaluates v1
│   ├── evaluator_v2.py        # evaluates v2
│   ├── opener_search.py       # finds the best opening word for v2
│   └── opener_results.csv     # opener search results
└── wordle/
    └── wordle.py              # Wordle game and feedback logic
```

## Older scripts

The v1 solver and the analysis scripts read their data with paths like `../data/answers.txt`, so run them from inside their own folder. For example:

```bash
cd solvers && python wordler_v1.py
cd experiments && python evaluate.py
cd data && python letter_frequency.py   # needs matplotlib
```

**v1 (`wordler_v1.py`)** scores the remaining answers by how common their letters are, both overall and by position. It shortlists the top 25. From those, it picks the word that leaves the fewest expected remaining answers. When the shortlist can't fully separate a small pool, it also considers non-answer guesses.

`data/scraper.py` (needs `requests` and `beautifulsoup4`) **overwrites** `data/answers.txt` with a freshly downloaded list.
