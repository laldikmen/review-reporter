"""Release alerts: exact test, multiple-comparison correction, and the alert rule."""

from review_reporter.alerts import find_alerts, fisher_greater, format_alerts, holm


def test_fisher_matches_a_hand_computed_value():
    # 3 of 3 new reviews vs 0 of 3 old: only 1 of C(6,3) = 20 splits is this extreme.
    assert abs(fisher_greater(3, 3, 0, 3) - 1 / 20) < 1e-12
    assert fisher_greater(0, 10, 5, 10) == 1.0  # a drop is never a significant rise


def test_holm_adjusts_in_input_order_and_stays_monotone():
    assert holm([0.01, 0.04, 0.03]) == [0.03, 0.06, 0.06]


def _versions(app, new, old, n_new=300, n_old=300):
    """Version-table rows for one app: {category: count}; the rest is praise."""
    rows = []
    for rank, ver, cats, n in [(1, "2.0", new, n_new), (2, "1.9", old, n_old)]:
        for cat, k in {**cats, "praise": n - sum(cats.values())}.items():
            rows.append({"app": app, "store": "play", "app_version": ver, "rank": rank,
                         "category": cat, "n": k, "share": k / n})
    return rows


def test_real_spike_alerts_but_noise_praise_and_drops_do_not():
    versions = (
        _versions("crashy", {"bug_crash": 40}, {"bug_crash": 12})     # 13% vs 4%: real
        + _versions("noisy", {"ads": 3}, {"ads": 1})                  # tiny counts
        + _versions("happy", {}, {"bug_crash": 30})                   # a drop
        + _versions("new_issue", {"account_access": 20}, {})          # absent before
    )
    alerts, n_tests = find_alerts(versions)
    assert n_tests == 4  # praise is never tested
    # Most significant first: 20 vs 0 beats 40 vs 12.
    assert [(a.app, a.category) for a in alerts] == [("new_issue", "account_access"),
                                                    ("crashy", "bug_crash")]
    assert alerts[0].p_adjusted <= alerts[1].p_adjusted
    a = alerts[1]
    assert (a.new_pct, a.old_pct, a.pts) == (13, 4, 9) and a.p_adjusted < 0.001
    assert a.line() == ("crashy (play) bug_crash: 13% of 2.0 reviews (40 of 300) vs 4% of 1.9 "
                        "(12 of 300), +9 pts (p < 0.001)")


def test_small_significant_change_is_not_alerted():
    # Big samples make a 2-point rise "significant", but it's below MIN_INCREASE_PTS.
    alerts, _ = find_alerts(_versions("big", {"ads": 700}, {"ads": 500}, 10_000, 10_000))
    assert alerts == []


def test_format_says_when_nothing_could_be_compared():
    assert "No app has two versions" in "\n".join(format_alerts([], 0))
    assert "rose significantly" in "\n".join(format_alerts([], 12))
