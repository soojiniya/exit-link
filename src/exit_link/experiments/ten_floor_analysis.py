"""Pre-registered analysis for ten_floor_v1 main/rehearsal plans (standard library only).

Unit of analysis: the paired repetition block. Block r of stratum s holds one Fixed+Retry
cell and one EXIT-LINK cell; each cell sends 3 messages, which are NOT treated as
independent samples. Per cell the endpoint proportion is (successes / messages with a known
outcome); per block the paired difference is d_r = p(EXIT-LINK) - p(Fixed+Retry).

Per stratum and endpoint (primary: arrival <= 6 s; secondary: ACK <= 6 s):
* counts: successes / messages for each method (same denominators, same rule);
* each method's rate with a 95 % block-bootstrap CI (resample blocks);
* mean paired difference with a 95 % percentile block-bootstrap CI
  (10,000 resamples, fixed seed); a CI collapses to a point when every block has the
  same difference and is reported as such;
* exact two-sided sign test on blocks with d_r != 0 (no distributional assumption beyond
  independent blocks), Holm-adjusted across the strata of one design.
Strata are never pooled. Pairs with a non-comparable or missing cell are excluded from the
primary set (listed with reasons) and kept in a sensitivity set of all completed pairs.
Messages whose arrival is unobservable count as 'unknown' and are reported, never as failures.
"""
import math
import random
from collections import Counter

from exit_link.experiments.ten_floor import METHODS, completed_cells, percentile

BOOTSTRAP = 10_000
SEED = 20261204
ENDPOINTS = ("primary", "secondary")


def cell_counts(cell):
    """Per-cell message counts for both endpoints (same rule for both methods)."""
    counts = dict(messages=len(cell["messages"]))
    primary = Counter(m.get("primary_endpoint", "unknown") for m in cell["messages"])
    counts["primary"] = dict(success=primary["success"], failure=primary["failure"], unknown=primary["unknown"])
    ack = sum(bool(m.get("ack_within_deadline")) for m in cell["messages"])
    counts["secondary"] = dict(success=ack, failure=len(cell["messages"]) - ack, unknown=0)
    counts["first_arrival_ms"] = [m["first_arrival_ms"] for m in cell["messages"]
                                  if m.get("arrived_within_deadline") and m.get("first_arrival_ms") is not None]
    counts["ack_ms"] = [m["client_elapsed_ms"] for m in cell["messages"]
                        if m.get("ack_within_deadline") and m.get("client_elapsed_ms") is not None]
    counts["arrived_late"] = sum(bool(m.get("arrived_late")) for m in cell["messages"])
    counts["duplicate_ack"] = sum(bool(m.get("ack_duplicate")) for m in cell["messages"])
    counts["retries"] = sum(max(0, m.get("attempt_count", 0) - 1) for m in cell["messages"])
    counts["retries_consumed_by_pending_duplicate"] = sum(m.get("retries_consumed_by_pending_duplicate", 0)
                                                          for m in cell["messages"])
    counts["deadline_cut"] = sum(a.get("outcome") == "deadline_cut" for m in cell["messages"] for a in m.get("attempts", []))
    return counts


def proportion(endpoint_counts):
    known = endpoint_counts["success"] + endpoint_counts["failure"]
    return endpoint_counts["success"] / known if known else None


def sign_test(differences):
    nonzero = [d for d in differences if d != 0]
    n = len(nonzero)
    if n == 0:
        return dict(n_nonzero=0, positive=0, p_value=1.0)
    positive = sum(d > 0 for d in nonzero)
    tail = sum(math.comb(n, i) for i in range(0, min(positive, n - positive) + 1)) / 2 ** n
    return dict(n_nonzero=n, positive=positive, p_value=min(1.0, 2 * tail))


def holm(p_values):
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    adjusted, running = [None] * len(p_values), 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, (len(p_values) - rank) * p_values[i]))
        adjusted[i] = running
    return adjusted


def bootstrap_ci(blocks, statistic, rng, resamples=BOOTSTRAP):
    if not blocks:
        return None
    values = []
    for _ in range(resamples):
        sample = [blocks[rng.randrange(len(blocks))] for _ in blocks]
        value = statistic(sample)
        if value is not None:
            values.append(value)
    values.sort()
    if not values:
        return None
    low, high = values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]
    return [round(low, 4), round(high, 4)]


def pooled_rate(blocks, method, endpoint):
    success = sum(b[method][endpoint]["success"] for b in blocks)
    known = sum(b[method][endpoint]["success"] + b[method][endpoint]["failure"] for b in blocks)
    return success / known if known else None


def mean_difference(blocks, endpoint):
    values = [proportion(b["exit_link"][endpoint]) - proportion(b["fixed_retry"][endpoint]) for b in blocks
              if proportion(b["exit_link"][endpoint]) is not None and proportion(b["fixed_retry"][endpoint]) is not None]
    return sum(values) / len(values) if values else None


def pairs(plan, cells):
    """(stratum, block) -> {method: (index, folder, cell)}"""
    paired = {}
    for index, spec in enumerate(plan["schedule"]):
        key = (spec["condition"], spec["fault_timing"], spec["repetition"])
        entry = paired.setdefault(key, {})
        entry[spec["method"]] = (index, *cells[index]) if index in cells else (index, None, None)
    return paired


def analyze(directory, resamples=BOOTSTRAP, seed=SEED):
    plan, cells = completed_cells(directory)
    rng = random.Random(seed)
    paired = pairs(plan, cells)
    strata = [tuple(s) for s in plan["strata"]]
    result = dict(stage=plan["stage"], design=plan.get("registered_design") or plan.get("variant"),
                  run_id=plan["run_id"], schedule_sha256=plan.get("schedule_sha256"),
                  cells_planned=len(plan["schedule"]), cells_completed=len(cells),
                  messages_completed=sum(len(c["messages"]) for _, c in cells.values()),
                  aborted=plan.get("aborted", []), analysis=dict(unit="paired repetition block", bootstrap=resamples,
                                                                 seed=seed, ci="95% percentile block bootstrap",
                                                                 test="exact two-sided sign test, Holm across strata"),
                  strata={})
    tests = {endpoint: [] for endpoint in ENDPOINTS}
    for stratum in strata:
        blocks, sensitivity, excluded = [], [], []
        for (condition, timing, repetition), entry in sorted(paired.items()):
            if (condition, timing) != stratum:
                continue
            members = {m: entry.get(m, (None, None, None)) for m in METHODS}
            missing = [m for m, (_, _, cell) in members.items() if cell is None]
            if missing:
                excluded.append(dict(block=repetition, reason=f"missing cell for {missing}"))
                continue
            block = {m: cell_counts(cell) for m, (_, _, cell) in members.items()}
            block["block"] = repetition
            block["cells"] = {m: folder.name for m, (_, folder, _) in members.items()}
            sensitivity.append(block)
            bad = [m for m, (_, _, cell) in members.items() if not cell["comparable"]]
            if bad:
                excluded.append(dict(block=repetition, reason=f"non-comparable cell for {bad}",
                                     cells=block["cells"]))
                continue
            blocks.append(block)
        row = dict(blocks_planned=plan["repetitions"], blocks_analysed=len(blocks), blocks_excluded=excluded,
                   endpoints={}, descriptive={}, sensitivity_all_completed_pairs={})
        for endpoint in ENDPOINTS:
            per_method = {}
            for method in METHODS:
                success = sum(b[method][endpoint]["success"] for b in blocks)
                messages = sum(b[method]["messages"] for b in blocks)
                unknown = sum(b[method][endpoint]["unknown"] for b in blocks)
                per_method[method] = dict(
                    successes=success, messages=messages, unknown=unknown,
                    rate=round(pooled_rate(blocks, method, endpoint), 4) if pooled_rate(blocks, method, endpoint) is not None else None,
                    rate_ci95=bootstrap_ci(blocks, lambda s, m=method, e=endpoint: pooled_rate(s, m, e), rng, resamples),
                    worst_case_rate=round(success / messages, 4) if messages else None,
                    best_case_rate=round((success + unknown) / messages, 4) if messages else None)
            differences = [proportion(b["exit_link"][endpoint]) - proportion(b["fixed_retry"][endpoint]) for b in blocks
                           if proportion(b["exit_link"][endpoint]) is not None and proportion(b["fixed_retry"][endpoint]) is not None]
            mean = mean_difference(blocks, endpoint)
            ci = bootstrap_ci(blocks, lambda s, e=endpoint: mean_difference(s, e), rng, resamples)
            test = sign_test(differences)
            tests[endpoint].append((stratum, test["p_value"]))
            row["endpoints"][endpoint] = dict(
                methods=per_method, paired_blocks=len(differences),
                mean_difference_exit_minus_fixed=round(mean, 4) if mean is not None else None,
                difference_ci95=ci, ci_degenerate=bool(ci and ci[0] == ci[1]),
                block_differences=Counter(round(d, 4) for d in differences), sign_test=test)
            all_diffs = [proportion(b["exit_link"][endpoint]) - proportion(b["fixed_retry"][endpoint]) for b in sensitivity
                         if proportion(b["exit_link"][endpoint]) is not None and proportion(b["fixed_retry"][endpoint]) is not None]
            row["sensitivity_all_completed_pairs"][endpoint] = dict(
                pairs=len(all_diffs), mean_difference=round(sum(all_diffs) / len(all_diffs), 4) if all_diffs else None)
        for method in METHODS:
            arrival = [v for b in blocks for v in b[method]["first_arrival_ms"]]
            ack = [v for b in blocks for v in b[method]["ack_ms"]]
            row["descriptive"][method] = dict(
                arrival_ms=dict(n=len(arrival), p50=percentile(arrival, .5), p90=percentile(arrival, .9),
                                max=max(arrival) if arrival else None),
                ack_ms=dict(n=len(ack), p50=percentile(ack, .5), p90=percentile(ack, .9), max=max(ack) if ack else None),
                **{k: sum(b[method][k] for b in blocks) for k in ("arrived_late", "duplicate_ack", "retries",
                                                                   "retries_consumed_by_pending_duplicate", "deadline_cut")})
        result["strata"][f"{stratum[0]}/{stratum[1]}"] = row
    for endpoint, entries in tests.items():
        adjusted = holm([p for _, p in entries])
        for (stratum, _), value in zip(entries, adjusted):
            result["strata"][f"{stratum[0]}/{stratum[1]}"]["endpoints"][endpoint]["sign_test"]["holm_p_value"] = round(value, 6)
    return result


def compare_fixed_retry_wait(basic_directory, supplementary_directory, resamples=BOOTSTRAP, seed=SEED):
    """Exploratory, pre-registered: does an equal 0.5 s retry pause change Fixed+Retry's result
    in the restart strata? Different runs, so blocks are resampled independently per plan."""
    rng = random.Random(seed + 1)
    out = {}
    plans = {}
    for name, directory in (("baseline", basic_directory), ("equal_pause", supplementary_directory)):
        plan, cells = completed_cells(directory)
        plans[name] = (plan, cells)
    for stratum in (("restart", "before_send"), ("restart", "inflight")):
        sets = {}
        for name, (plan, cells) in plans.items():
            blocks = []
            for (condition, timing, repetition), entry in sorted(pairs(plan, cells).items()):
                index, folder, cell = entry.get("fixed_retry", (None, None, None))
                if (condition, timing) == stratum and cell is not None and cell["comparable"]:
                    blocks.append({"fixed_retry": cell_counts(cell)})
            sets[name] = blocks
        row = {}
        for endpoint in ENDPOINTS:
            rates = {name: pooled_rate(blocks, "fixed_retry", endpoint) for name, blocks in sets.items()}
            draws = []
            for _ in range(resamples):
                a = [sets["equal_pause"][rng.randrange(len(sets["equal_pause"]))] for _ in sets["equal_pause"]] if sets["equal_pause"] else []
                b = [sets["baseline"][rng.randrange(len(sets["baseline"]))] for _ in sets["baseline"]] if sets["baseline"] else []
                ra, rb = pooled_rate(a, "fixed_retry", endpoint), pooled_rate(b, "fixed_retry", endpoint)
                if ra is not None and rb is not None:
                    draws.append(ra - rb)
            draws.sort()
            row[endpoint] = dict(
                blocks={k: len(v) for k, v in sets.items()},
                rates={k: (round(v, 4) if v is not None else None) for k, v in rates.items()},
                difference_equal_pause_minus_baseline=round(rates["equal_pause"] - rates["baseline"], 4)
                if None not in rates.values() else None,
                difference_ci95=[round(draws[int(0.025 * (len(draws) - 1))], 4), round(draws[int(0.975 * (len(draws) - 1))], 4)]
                if draws else None)
        out[f"{stratum[0]}/{stratum[1]}"] = row
    return out
