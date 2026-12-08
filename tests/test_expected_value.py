"""Fix 4: expected-value cycle score (cycle_value + select_cycles(node_p=...))."""
import itertools
import random

import networkx as nx
import pytest

from cycle_arbitration import (
    cycle_success_prob,
    cycle_value,
    cycle_weight,
    enumerate_cycles,
    select_cycles,
)

QUIET = dict(log=lambda *a: None)


def graph(*edges):
    G = nx.DiGraph()
    for u, v, w in edges:
        G.add_edge(u, v, weight=w)
    return G


def four_vs_two(w4=0.9, w2=0.6):
    """One 4-cycle A>B>C>D>A (w4 per edge) over two 2-cycles A<>B, C<>D (w2)."""
    return graph(
        ("A", "B", w4), ("B", "C", w4), ("C", "D", w4), ("D", "A", w4),
        ("B", "A", w2), ("D", "C", w2),
    )


def total(G, cycles, **kw):
    return sum(cycle_value(G, c, **kw) for c in cycles)


# ---------------------------------------------------------------- formula

def test_formula_matches_hand_calculation():
    G = graph(("a", "b", 0.8), ("b", "a", 0.8))
    p = {"a": 0.1, "b": 0.1}
    P = 0.9 * 0.9
    expected = 1.6 * P - 0.1 * 2 * (1 - P)
    assert cycle_success_prob(["a", "b"], p) == pytest.approx(P)
    assert cycle_value(G, ["a", "b"], p) == pytest.approx(expected)


def test_without_reliability_value_is_the_plain_weight_sum():
    G = four_vs_two()
    for c in enumerate_cycles(G, 4):
        assert cycle_value(G, c) == pytest.approx(cycle_weight(G, c))
        assert cycle_value(G, c, {}) == pytest.approx(cycle_weight(G, c))


def test_missing_users_get_default_p():
    G = graph(("a", "b", 0.8), ("b", "a", 0.8))
    assert cycle_value(G, ["a", "b"], {"a": 0.2}, default_p=0.2) == pytest.approx(
        cycle_value(G, ["a", "b"], {"a": 0.2, "b": 0.2})
    )


def test_certain_failure_is_negative():
    G = graph(("a", "b", 0.8), ("b", "a", 0.8))
    assert cycle_value(G, ["a", "b"], {"a": 1.0, "b": 0.0}) == pytest.approx(-0.2)


def test_value_never_exceeds_weight_sum_for_valid_p():
    G = four_vs_two()
    rng = random.Random(1)
    for c in enumerate_cycles(G, 4):
        p = {u: rng.random() for u in c}
        assert cycle_value(G, c, p) <= cycle_weight(G, c) + 1e-12


# -------------------------------------------------- backwards compatibility

@pytest.mark.parametrize("solver", ["greedy", "ilp"])
def test_no_node_p_gives_the_old_selection(solver):
    G = four_vs_two()
    old, _, _ = select_cycles(G, 4, solver=solver, **QUIET)
    new, _, _ = select_cycles(G, 4, solver=solver, node_p=None, **QUIET)
    assert sorted(map(sorted, old)) == sorted(map(sorted, new))
    assert sorted(old[0]) == ["A", "B", "C", "D"]  # 3.6 beats 3.0


# --------------------------------------------- the behaviour we want (fix 4)

def test_reliable_users_keep_the_long_cycle():
    G = four_vs_two()
    p = {u: 0.04 for u in "ABCD"}
    cycles, _, _ = select_cycles(G, 4, solver="ilp", node_p=p, **QUIET)
    assert [sorted(c) for c in cycles] == [["A", "B", "C", "D"]]


def test_one_flaky_member_pushes_it_to_two_cycles():
    G = four_vs_two()
    p = {"A": 0.04, "B": 0.04, "C": 0.04, "D": 0.30}
    cycles, _, _ = select_cycles(G, 4, solver="ilp", node_p=p, **QUIET)
    assert sorted(sorted(c) for c in cycles) == [["A", "B"], ["C", "D"]]
    # ... and that really is worth more in expectation
    long_value = cycle_value(G, ["A", "B", "C", "D"], p)
    assert total(G, cycles, node_p=p) > long_value


@pytest.mark.parametrize("solver", ["greedy", "ilp"])
def test_cycles_not_worth_proposing_are_dropped(solver):
    G = graph(("a", "b", 0.5), ("b", "a", 0.5))
    p = {"a": 0.64, "b": 0.64}
    assert cycle_value(G, ["a", "b"], p) < 0
    cycles, remaining, _ = select_cycles(G, 4, solver=solver, node_p=p, **QUIET)
    assert cycles == [] and remaining == {"a", "b"}


@pytest.mark.parametrize("solver", ["greedy", "ilp"])
def test_cycle_ok_removes_cycles_from_the_pool(solver):
    G = four_vs_two()
    cycles, _, _ = select_cycles(
        G, 4, solver=solver, cycle_ok=lambda c: len(c) == 2, **QUIET
    )
    assert sorted(sorted(c) for c in cycles) == [["A", "B"], ["C", "D"]]


# ------------------------------------- optimality against brute force

def _random_graph(rng, n=7, density=0.35):
    G = nx.DiGraph()
    G.add_nodes_from(range(n))
    for u in range(n):
        for v in range(n):
            if u != v and rng.random() < density:
                G.add_edge(u, v, weight=round(rng.uniform(0.5, 1.0), 2))
    return G


def _best_packing_value(G, pool, value):
    best = 0.0
    for r in range(len(pool) + 1):
        for combo in itertools.combinations(range(len(pool)), r):
            used, ok = set(), True
            for i in combo:
                if used & set(pool[i]):
                    ok = False
                    break
                used |= set(pool[i])
            if ok:
                best = max(best, sum(value(pool[i]) for i in combo))
        if r > 4:
            break
    return best


@pytest.mark.parametrize("seed", range(6))
def test_ilp_is_optimal_and_never_worse_than_greedy(seed):
    rng = random.Random(seed)
    G = _random_graph(rng)
    p = {u: rng.choice([0.04, 0.2, 0.5]) for u in G.nodes()}

    def value(c):
        return cycle_value(G, c, p)

    pool = [c for c in enumerate_cycles(G, 4) if value(c) > 0]
    ilp, _, _ = select_cycles(G, 4, solver="ilp", node_p=p, **QUIET)
    greedy, _, _ = select_cycles(G, 4, solver="greedy", node_p=p, **QUIET)

    assert total(G, ilp, node_p=p) >= total(G, greedy, node_p=p) - 1e-9
    assert total(G, ilp, node_p=p) == pytest.approx(
        _best_packing_value(G, pool, value), abs=1e-6
    )
    for sel in (ilp, greedy):
        members = [u for c in sel for u in c]
        assert len(members) == len(set(members))  # no user in two cycles
        assert all(value(c) > 0 for c in sel)
