"""Synthetic compaction events and timers only."""
import unittest
from pathlib import Path

import study


class HumanOrigins(unittest.TestCase):
    def setUp(self):
        examples = Path(__file__).parent / "examples"
        self.design = study.read_json(examples / "design.json")
        self.case = study.read_json(examples / self.design["cases"][0])
        self.profile = dict(self.design["profiles"][1], mode="human_field")

    def pair(self, target, off, on, *, declared="natural", complete=True, person="p1"):
        profile = self.profile.copy()
        if declared is not None:
            profile["compaction_origin"] = declared
        design = dict(self.design, profiles=[profile], targets=[target])
        plan = study.freeze(design, [self.case])
        judge = {"ref": "fixture", "values": self.case["rubric"]}
        rows = []
        for a in plan["assignments"]:
            run, arm = a["id"], a["arm"]
            events = [{"id": str(i), "type": "compaction/end", "success": True, "session": run,
                       **({"origin": origin} if origin is not None else {})}
                      for i, origin in enumerate(off if arm == "off" else on)]
            rows.append({
                "id": run, "arm": arm, "fingerprint": plan["fingerprint"], "status": "complete",
                "profile_digest": study.digest(profile), "case_digest": study.digest(self.case),
                "trace": {"source": "fixture", "complete": arm == "off" or complete,
                          "legs": [{"host": "dsh", "session": run, "events": events}]},
                "exposure": {"complete": True, "ref": "fixture", "checkpoints": {
                    f"turn-{i+1}": {"input": study.digest(arm), "decision": study.digest(None)}
                    for i in range(len(self.case["turns"]))}},
                "stages": {"final": judge, "used": dict(judge, kind="independent_action")},
                "cost": {"ref": "wall", "run_id": run, "clock": "run_elapsed_s", "seconds": 10,
                         "max_output_tokens": 16},
                "human_timer": {"kind": "observed_active", "complete": True, "source": "fixture",
                                "person": "p1" if arm == "off" else person, "run_id": run,
                                "wall_ref": "wall", "clock": "run_elapsed_s",
                                "intervals_s": [[0, 8 if arm == "off" else 3]]},
            })
        return study.score(plan, [self.case], rows)["groups"][0]

    def test_mixed_events_do_not_prove_quality_or_matched_time(self):
        group = self.pair(5, ["natural"] * 5, ["natural"] * 3 + ["forced", "unknown"])
        on = group["arms"]["on"]
        self.assertEqual(1, group["arms"]["off"]["evidenced_success"])
        self.assertEqual(0, on["target_observed"])
        self.assertEqual(0, on["evidenced_success"])
        self.assertEqual({"mixed_origins": 1, "unknown_origin": 1}, on["target_issues"])
        self.assertEqual({"natural": 3, "forced": 1, "unknown": 1}, on["native_origins"])
        self.assertEqual(1, on["assigned"])
        self.assertEqual({"complete": 1}, on["status"])
        self.assertEqual(3/60, on["known_cost"]["minutes"]["sum"])
        paired = group["paired_vs_off"]["on"]
        self.assertEqual(-1, paired["started_pair_success"]["mean"])
        self.assertAlmostEqual(5/60, paired["minutes"]["mean"])
        self.assertEqual(1, paired["minutes"]["assigned_pairs"])
        self.assertEqual(0, paired["minutes"]["unknown_pairs"])
        for metric in ("success", "observed_change_success", "target_minutes"):
            self.assertEqual(0, paired[metric]["pairs"])
            self.assertIsNone(paired[metric]["mean"])
        self.assertEqual(1, paired["target_minutes"]["excluded_timed_pairs"])

    def test_same_declared_origin_and_complete_zero(self):
        for origin in ("forced", "natural", None):
            for n in (0, 5, 10) if origin else (0,):
                with self.subTest(origin=origin, n=n):
                    group = self.pair(n, [origin] * n, [origin] * n, declared=origin)
                    for arm in group["arms"].values():
                        self.assertEqual(1, arm["target_observed"])
                        self.assertEqual(1, arm["evidenced_success"])
                        self.assertEqual({}, arm["target_issues"])
                    paired = group["paired_vs_off"]["on"]
                    self.assertEqual(1, paired["success"]["pairs"])
                    self.assertEqual(1, paired["observed_change_success"]["pairs"])
                    self.assertEqual(1, paired["target_minutes"]["pairs"])
                    self.assertAlmostEqual(5/60, paired["target_minutes"]["mean"])
                    self.assertEqual(0, paired["target_minutes"]["excluded_timed_pairs"])

    def test_bad_sources_counts_and_missing_traces_preserve_raw_timing(self):
        for n, events, options, issue in (
            (0, ["natural"], {}, "count_mismatch"),
            (0, [], {"complete": False}, "unverified_trace"),
            (5, ["forced"] * 5, {}, "wrong_origin"),
            (5, ["natural"] * 4 + ["forced"], {}, "mixed_origins"),
            (5, ["unknown"] * 5, {}, "unknown_origin"),
            (5, ["natural"] * 4 + [None], {}, "unknown_origin"),
            (5, ["natural"] * 5, {"declared": None}, "undeclared_origin"),
            (10, ["natural"] * 9, {}, "count_mismatch"),
            (10, ["natural"] * 11, {}, "count_mismatch"),
        ):
            with self.subTest(n=n, events=events, options=options):
                group = self.pair(n, ["natural"] * n, events, **options)
                on = group["arms"]["on"]
                self.assertEqual(0, on["target_observed"])
                self.assertEqual({issue: 1}, on["target_issues"])
                self.assertEqual(len(events), sum(on["native_origins"].values()))
                paired = group["paired_vs_off"]["on"]
                self.assertEqual(1, paired["minutes"]["pairs"])
                self.assertEqual(0, paired["success"]["pairs"])
                self.assertEqual(0, paired["target_minutes"]["pairs"])

    def test_matching_timer_and_target_required_on_both_sides(self):
        events = ["natural"] * 5
        bad_off = self.pair(5, ["forced"] * 5, events)["paired_vs_off"]["on"]
        self.assertEqual(0, bad_off["target_minutes"]["pairs"])
        other = self.pair(5, events, events, person="p2")["paired_vs_off"]["on"]
        self.assertEqual(1, other["success"]["pairs"])
        self.assertEqual(1, other["minutes"]["different_person_pairs"])
        self.assertEqual(0, other["target_minutes"]["pairs"])
        self.assertEqual(0, other["target_minutes"]["excluded_timed_pairs"])

    def test_origin_is_frozen_before_receipts(self):
        def freeze(origin):
            profile = dict(self.profile, compaction_origin=origin)
            return study.freeze(dict(self.design, profiles=[profile]), [self.case])

        self.assertNotEqual(freeze("forced")["fingerprint"], freeze("natural")["fingerprint"])
        for invalid in ("unknown", "auto", None, False, ["natural"]):
            with self.subTest(origin=invalid), self.assertRaisesRegex(ValueError, "compaction origin"):
                freeze(invalid)
