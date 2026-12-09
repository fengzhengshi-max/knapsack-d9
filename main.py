#!/usr/bin/env python3
"""Exact 0/1 knapsack solver for the make.fun bounty
"0/1 Knapsack Blitz: Fastest Solver Wins".

Reads one batch of cases and writes one answer line per case: the largest
total value of a set of items, each taken at most once, whose total weight
is at most the capacity W. Every answer is the exact optimum; no heuristics.

Input / output contract (per the bounty rules, which override the brief):
the grader mounts the batch at /input/<id>.in and reads /output/<id>.out,
so this program reads the single .in file under /input and writes the
same id with a .out suffix under /output. Standard input is closed and
standard output is not read by the grader. For local runs, pass the paths
on the command line (``python3 main.py in.txt out.txt``); with no paths
and no /input directory it falls back to stdin/stdout.

Input format: a first line with T, the number of cases; then per case a
line with N and W, then N lines of ``weight value``. Bounds: 1 <= T <= 2000,
0 <= N <= 20000 (at most 60000 items per test), 0 <= W <= 10**18,
1 <= weight <= 10**12, 0 <= value <= 10**9.

Method: every case meets at least one of four bounds (rules), so the
solver picks, per case, the cheapest exact method for that case:

1. all usable items fit (their total weight <= W): the answer is their
   total value -- one pass, no DP at all;
2. weight DP (O(n * W)) when n * W is small -- a dense table updated with
   a list comprehension, the fastest exact loop CPython offers here;
3. value DP (O(n * total value)) when n * total value is small -- a table
   of the minimum weight reaching each value, same comprehension trick;
4. meet in the middle when n <= 30 -- split the items, enumerate both
   halves, keep the Pareto-best pairs of one half and binary-search it;
5. a sparse Pareto-frontier DP as a defensive fallback if a case met none
   of the bounds above (the rules say that cannot happen).

Items heavier than W can never be used and items of value 0 add nothing,
so both are dropped before any method runs. The program is deterministic:
two runs over the same input write byte-identical output.
"""

import os
import sys
from bisect import bisect_right

# A case is only ever solved by a DP whose table the rules bound:
# n * W <= 2_000_000 for the weight DP, n * total value <= 2_000_000
# for the value DP. Anything above that is handed to meet in the middle
# (n <= 30) or to the Pareto fallback.
_DP_CELL_LIMIT = 2_000_000
# Cost of one meet-in-the-middle subset, measured in weight-DP cells:
# enumerating 2**15 subsets takes about 56 ms here, while 1.2M weight-DP
# cells take about 80 ms, so one subset costs ~26 cells; 30 leaves
# a small margin for the sort and the binary searches on top.
_MITM_CELLS_PER_SUBSET = 30
_MITM_MAX_N = 32


def solve_weight_dp(items, capacity):
    """Dense DP over capacities. dp[c] = best value with weight <= c.

    Each item is folded in with one list comprehension over the tail of
    the table: new value at capacity c is max(dp[c], dp[c - w] + v).
    The right-hand side list is built in full before the slice assignment
    runs, so no item is ever counted twice.
    """
    dp = [0] * (capacity + 1)
    for w, v in items:
        dp[w:] = [a if a >= b + v else b + v
                  for a, b in zip(dp[w:], dp)]
    return dp[capacity]


def solve_value_dp(items, capacity):
    """Dense DP over values. dp[x] = least weight reaching value x.

    Same comprehension trick as the weight DP, but with min over weights.
    The answer is the largest value whose least weight fits the capacity.
    """
    total_value = 0
    for _, v in items:
        total_value += v
    unreachable = 1 << 62
    dp = [unreachable] * (total_value + 1)
    dp[0] = 0
    for w, v in items:
        dp[v:] = [a if a <= b + w else b + w
                  for a, b in zip(dp[v:], dp)]
    for value in range(total_value, -1, -1):
        if dp[value] <= capacity:
            return value
    return 0


def _subsets_capped(part, capacity):
    """All (weight, value) pairs of subsets of part that fit capacity."""
    pairs = [(0, 0)]
    for w, v in part:
        pairs += [(a + w, b + v) for a, b in pairs if a + w <= capacity]
    return pairs


def solve_mitm(items, capacity):
    """Meet in the middle: split, enumerate, prune, binary-search.

    The right half is sorted by weight and thinned to pairs no other pair
    beats (weight ascending, value strictly increasing). Each left pair
    then takes the best right pair that still fits, via bisect.
    """
    half = len(items) // 2
    left = _subsets_capped(items[:half], capacity)
    right = _subsets_capped(items[half:], capacity)
    right.sort()
    right_weights = []
    right_values = []
    best_so_far = -1
    for w, v in right:
        if v > best_so_far:
            right_weights.append(w)
            right_values.append(v)
            best_so_far = v
    best = 0
    for w, v in left:
        i = bisect_right(right_weights, capacity - w) - 1
        if i >= 0:
            total = v + right_values[i]
            if total > best:
                best = total
    return best


def solve_pareto(items, capacity):
    """Sparse DP over the Pareto frontier of (weight, value) pairs.

    Keeps only pairs no other pair beats: weights ascending, values
    strictly increasing. Exact, and cheap whenever the frontier stays
    small; used only when no dense DP or meet in the middle applies.
    """
    frontier = [(0, 0)]
    for w, v in items:
        shifted = [(a + w, b + v) for a, b in frontier
                   if a + w <= capacity]
        merged = sorted(frontier + shifted)
        kept = []
        best_so_far = -1
        for a, b in merged:
            if b > best_so_far:
                kept.append((a, b))
                best_so_far = b
        frontier = kept
    return frontier[-1][1] if frontier else 0


def solve_case(items, capacity):
    """Best total value for one case. items are usable (w <= W, v > 0)."""
    n = len(items)
    if n == 0 or capacity == 0:
        return 0
    total_weight = 0
    total_value = 0
    for w, v in items:
        total_weight += w
        total_value += v
    if total_weight <= capacity:
        return total_value

    # Estimated costs, in weight-DP cells, of the methods that apply.
    weight_cells = n * capacity
    weight_cost = weight_cells if weight_cells <= _DP_CELL_LIMIT else None
    value_cells = n * total_value
    value_cost = value_cells if value_cells <= _DP_CELL_LIMIT else None
    mitm_cost = None
    if n <= _MITM_MAX_N:
        mitm_cost = (1 << (n // 2 + (n % 2))) * _MITM_CELLS_PER_SUBSET

    cheapest = None
    method = None
    for cost, name in ((weight_cost, "w"), (value_cost, "v"),
                       (mitm_cost, "m")):
        if cost is not None and (cheapest is None or cost < cheapest):
            cheapest = cost
            method = name
    if method == "w":
        return solve_weight_dp(items, capacity)
    if method == "v":
        return solve_value_dp(items, capacity)
    if method == "m":
        return solve_mitm(items, capacity)
    return solve_pareto(items, capacity)


def solve_all(numbers):
    """Parse the whole batch (flat ints) and solve every case."""
    if not numbers:
        return []
    count = numbers[0]
    pos = 1
    answers = []
    for _ in range(count):
        n = numbers[pos]
        capacity = numbers[pos + 1]
        pos += 2
        items = []
        for _ in range(n):
            w = numbers[pos]
            v = numbers[pos + 1]
            pos += 2
            if w <= capacity and v > 0:
                items.append((w, v))
        answers.append(str(solve_case(items, capacity)))
    return answers


def locate_io(argv):
    """Return (input path, output path) or (None, None) for stdin/stdout.

    Grader mode: the single .in file under /input decides both paths.
    Local mode: two command-line arguments, or stdin/stdout.
    """
    if len(argv) >= 3:
        return argv[1], argv[2]
    try:
        names = [name for name in os.listdir("/input")
                 if name.endswith(".in")]
    except OSError:
        names = []
    if names:
        stem = names[0][:-3]
        return "/input/" + names[0], "/output/" + stem + ".out"
    return None, None


def main(argv):
    in_path, out_path = locate_io(argv)
    if in_path is None:
        data = sys.stdin.buffer.read()
    else:
        with open(in_path, "rb") as handle:
            data = handle.read()
    answers = solve_all(list(map(int, data.split())))
    text = "\n".join(answers)
    if answers:
        text += "\n"
    if out_path is None:
        sys.stdout.write(text)
    else:
        directory = os.path.dirname(out_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(out_path, "w") as handle:
            handle.write(text)


if __name__ == "__main__":
    main(sys.argv)
