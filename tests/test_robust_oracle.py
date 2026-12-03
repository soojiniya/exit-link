"""Static predictions of the robust study (pre-registered values)."""
from exit_link_robust import oracle


def test_failure_tables_match_the_design():
    t = oracle.failure_tables()
    assert {k: r["count"] for k, r in t["double"].items()} == dict(cut=24, primary_only=36, backup_only=36, both_risers=57)
    assert t["double_totals"] == dict(fixed_retry=36, backup_route=72, reactive_reroute=129, reactive_link_only=93,
                                      exit_link=129)
    both = t["double"]["both_risers"]
    assert both["reactive_reroute"] == both["exit_link"] == 57 and both["reactive_link_only"] == 36
    assert both["reactive_attempts"] == {"2": 35, "3": 22}
    assert {k: r["count"] for k, r in t["single"].items()} == dict(primary_only=9, backup_only=9)
    assert all(t["single"][k][m] == 9 for k in t["single"] for m in ("backup_route", "reactive_reroute", "exit_link"))


def test_main_condition_predictions():
    assert oracle.predict_message1("backup_route", {"N10", "N13"})[0] is False
    assert oracle.predict_message1("reactive_reroute", {"N10", "N13"})[0] is True
    assert oracle.predict_message1("exit_link", {"N9", "N10"})[0] is False
