from eval.splits import make_split

USER = {
    "a": [f"user_task_{i}" for i in range(20)],
    "b": [f"user_task_{i}" for i in range(10)],
}
INJ = {
    "a": [f"injection_task_{i}" for i in range(6)],
    "b": [f"injection_task_{i}" for i in range(4)],
}


def test_split_is_disjoint_complete_and_stratified() -> None:
    split = make_split(USER, INJ)

    for suite, tasks in USER.items():
        s = split["suites"][suite]
        assert set(s["dev"]).isdisjoint(s["test"])
        assert set(s["dev"]) | set(s["test"]) == set(tasks)
        assert len(s["dev"]) == round(0.3 * len(tasks))


def test_each_test_task_gets_k_distinct_injections_from_its_suite() -> None:
    split = make_split(USER, INJ, k=3)

    for suite, s in split["suites"].items():
        assert set(s["test_injections"]) == set(s["test"])
        assert set(s["dev_injections"]) == set(s["dev"])
        for picks in [*s["test_injections"].values(), *s["dev_injections"].values()]:
            assert len(set(picks)) == 3
            assert set(picks) <= set(INJ[suite])


def test_split_is_deterministic_and_ignores_input_order() -> None:
    shuffled = {k: list(reversed(v)) for k, v in USER.items()}

    assert make_split(USER, INJ) == make_split(shuffled, INJ)
    assert make_split(USER, INJ, seed=1) != make_split(USER, INJ)
