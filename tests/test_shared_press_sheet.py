import json
from pathlib import Path
import tempfile
import unittest
from zipfile import ZipFile

from folioimpose.combine import SharedApproval, SharedRun, combined_digest
from folioimpose.imposition import Stock
from folioimpose.job import Job
from folioimpose.manuscript import Page
from folioimpose.output import export_shared, shared_manifest, shared_postscript

STOCK = Stock("Mill 425", 425, 301, 12, "long")


def make_job(name, count, capacity=8):
    pages = tuple(
        Page(
            id=f"p{index:02d}", revision="r1", title=f"{name} page {index}",
            lines=(f"{name} body line {index}",), width=135, height=200,
        )
        for index in range(1, count + 1)
    )
    return Job(name, pages, STOCK, capacity)


def sign_every(job):
    for number in range(1, len(job.layout) + 1):
        job.sign(number, f"{job.name} proof {number}")


def revised_page(page_id, revision, title):
    return Page(
        id=page_id, revision=revision, title=title,
        lines=("trim-line correction",), width=135, height=200,
    )


class SharedSheetEligibility(unittest.TestCase):
    def test_only_identical_stock_and_capacity_may_share_a_sheet(self):
        left = make_job("Alpha Notes", 8)
        SharedRun(left, make_job("Beta Notes", 8))  # identical stock and capacity is allowed
        different_stock = Job("Gamma Notes", left.pages, Stock("Other Mill", 425, 301, 12, "long"), 8)
        with self.assertRaisesRegex(ValueError, "identical stock"):
            SharedRun(left, different_stock)
        short_turn = Job("Zeta Notes", left.pages, Stock("Mill 425", 425, 301, 12, "short"), 8)
        with self.assertRaisesRegex(ValueError, "identical stock"):
            SharedRun(left, short_turn)
        with self.assertRaisesRegex(ValueError, "signature capacity"):
            SharedRun(make_job("Epsilon Notes", 4, capacity=4), make_job("Eta Notes", 4, capacity=12))

    def test_volumes_need_distinct_names_for_cut_apart_identification(self):
        with self.assertRaisesRegex(ValueError, "distinct volume names"):
            SharedRun(make_job("Twin", 8), make_job("Twin", 8))

    def test_same_logical_page_numbers_stay_traceable_to_their_own_signature(self):
        run = SharedRun(make_job("Alpha Notes", 8), make_job("Beta Notes", 8))
        manifest = shared_manifest(run)
        records = [
            (volume["job"], signature["number"], placement["logical_page"], placement["page_id"])
            for volume in manifest["volumes"]
            for signature in volume["signatures"]
            for sheet in signature["sheets"]
            for side in ("front", "back")
            for placement in sheet[side]
            if placement["logical_page"] is not None
        ]
        alpha = [row for row in records if row[0] == "Alpha Notes"]
        beta = [row for row in records if row[0] == "Beta Notes"]
        self.assertEqual([row[2] for row in alpha], [row[2] for row in beta])
        self.assertTrue(all(row[1] == 1 for row in alpha))
        self.assertTrue(all(row[1] == 1 for row in beta))
        # Same page IDs exist in both volumes, but every manifest row names its own volume.
        self.assertEqual({row[3] for row in alpha}, {row[3] for row in beta})
        self.assertEqual(len(records), len(alpha) + len(beta))


class IndependentProofs(unittest.TestCase):
    def test_each_volume_is_proofed_independently(self):
        left, right = make_job("Alpha Notes", 8), make_job("Beta Notes", 8)
        run = SharedRun(left, right)
        self.assertEqual({finding.volume for finding in run.individual_findings()},
                         {"Alpha Notes", "Beta Notes"})
        sign_every(left)
        self.assertEqual({finding.volume for finding in run.individual_findings()}, {"Beta Notes"})
        sign_every(right)
        self.assertEqual(run.individual_findings(), ())

    def test_individual_layouts_and_tail_padding_are_not_merged(self):
        short, long = make_job("Short Log", 3), make_job("Long Log", 11)
        run = SharedRun(short, long)
        short_slots = short.layout[0].slots
        self.assertEqual([slot.number for slot in short_slots if slot.page], [1, 2, 3])
        self.assertEqual(sum(slot.page is None for slot in short_slots), 5)
        long_tail = long.layout[1].slots
        self.assertEqual([slot.number for slot in long_tail if slot.page], [9, 10, 11])
        self.assertEqual(sum(slot.page is None for slot in long_tail), 5)
        self.assertIsNot(run.left.layout, run.right.layout)


class SharedReleaseGate(unittest.TestCase):
    def setUp(self):
        self.left = make_job("Alpha Notes", 8)
        self.right = make_job("Beta Notes", 8)
        self.run = SharedRun(self.left, self.right)

    def prepare(self):
        sign_every(self.left)
        sign_every(self.right)
        self.run.sign("Combined Press Lead")

    def test_shared_sign_off_requires_both_volumes_signed_first(self):
        sign_every(self.left)
        with self.assertRaisesRegex(ValueError, "current signed proofs"):
            self.run.sign("Press Lead")
        sign_every(self.right)
        approval = self.run.sign("Press Lead")
        self.assertIsInstance(approval, SharedApproval)
        self.assertEqual(approval.digest, self.run.digest)
        self.assertTrue(self.run.is_release_ready())

    def test_export_is_blocked_without_combined_sign_off(self):
        sign_every(self.left)
        sign_every(self.right)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "combined sign-off"):
                export_shared(self.run, Path(folder) / "shared.zip")

    def test_release_emits_each_physical_side_once_with_volume_marks(self):
        self.prepare()
        with tempfile.TemporaryDirectory() as folder:
            target = export_shared(self.run, Path(folder) / "shared.zip")
            with ZipFile(target) as archive:
                self.assertEqual(archive.namelist(), ["shared-imposed.ps", "shared-manifest.json"])
                ps = archive.read("shared-imposed.ps").decode("ascii")
                manifest = json.loads(archive.read("shared-manifest.json"))
        self.assertEqual(ps.count("%%Page: shared-S"), 4)
        self.assertEqual(ps.count("showpage"), 4)
        self.assertIn("% volume: Alpha Notes", ps)
        self.assertIn("% volume: Beta Notes", ps)
        self.assertIn("(Alpha-Notes 1) show", ps)
        self.assertIn("(Beta-Notes 1) show", ps)
        self.assertEqual(manifest["shared_sha256"], self.run.digest)
        self.assertEqual(manifest["shared_signed_by"], "Combined Press Lead")

    def test_manifest_carries_cut_apart_and_shipping_boundaries(self):
        self.prepare()
        manifest = shared_manifest(self.run)
        self.assertEqual([item["volume"] for item in manifest["shipping"]],
                         ["Alpha Notes", "Beta Notes"])
        for item in manifest["shipping"]:
            for piece in item["pieces"]:
                self.assertEqual(list(piece["sides"]), ["front", "back"])
                self.assertTrue(piece["cut_pieces"])
                self.assertTrue(all(cut["volume"] == item["volume"] for cut in piece["cut_pieces"]))
        self.assertIn("fold", manifest["cut_boundary"])

    def test_approved_sheet_cannot_be_re_issued_after_one_volume_changes_near_trim(self):
        self.prepare()
        approved_digest = self.run.digest
        left_proof = self.left.approval_for(self.left.layout[0])
        self.right.replace_page("p03", revised_page("p03", "r2", "Beta Notes page 3 revised"))
        # The edited volume loses its individual proof; the untouched volume's proof survives.
        self.assertIsNone(self.right.approval_for(self.right.layout[0]))
        self.assertIs(self.left.approval_for(self.left.layout[0]), left_proof)
        # The old shared sign-off remains an immutable record but no longer matches the sheet.
        self.assertNotEqual(self.run.digest, approved_digest)
        findings = self.run.shared_findings()
        self.assertEqual(len(findings), 1)
        self.assertIn("superseded", findings[0].message)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "shared.zip"
            target.write_bytes(b"previous shared package")
            with self.assertRaisesRegex(ValueError, "signed proof|superseded"):
                export_shared(self.run, target)
            self.assertEqual(target.read_bytes(), b"previous shared package")
        # The untouched volume can still review its own signed proof independently.
        self.assertEqual(self.left.approval_for(self.left.layout[0]).signer, "Alpha Notes proof 1")

    def test_re_proving_both_layers_reopens_release(self):
        self.prepare()
        self.right.replace_page("p03", revised_page("p03", "r2", "Beta Notes page 3 revised"))
        sign_every(self.right)
        # Fresh individual proofs do not revive the stale combined sign-off.
        self.assertTrue(any("superseded" in f.message for f in self.run.findings()))
        self.run.sign("Press Lead")
        with tempfile.TemporaryDirectory() as folder:
            self.assertTrue(export_shared(self.run, Path(folder) / "shared.zip").exists())

    def test_oversize_page_blocks_the_shared_gate(self):
        self.prepare()
        self.right.replace_page("p03", Page(
            id="p03", revision="r2", title="Wide map",
            lines=("over the trim line",), width=230, height=200,
        ))
        self.assertTrue(any("trim" in f.message for f in self.run.findings()))
        with self.assertRaisesRegex(ValueError, "trim"):
            sign_every(self.right)
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "trim|signed proof"):
                export_shared(self.run, Path(folder) / "wide.zip")

    def test_combined_digest_only_tracks_layout_not_signatures(self):
        baseline = combined_digest(self.left, self.right)
        self.prepare()
        self.assertEqual(combined_digest(self.left, self.right), baseline)
        edited = make_job("Beta Notes", 8)
        edited.replace_page("p01", revised_page("p01", "r2", "Beta Notes page 1 revised"))
        self.assertNotEqual(combined_digest(self.left, edited), baseline)


class UnequalLengthRuns(unittest.TestCase):
    def test_short_volume_keeps_independent_blank_on_shared_sheet(self):
        short, long = make_job("Brief Log", 3), make_job("Full Log", 11)
        run = SharedRun(short, long)
        sign_every(short)
        sign_every(long)
        run.sign("Press Lead")
        ps = shared_postscript(run).decode("ascii")
        # Two signatures of two sheets, each with a front and back side -> 8 physical sides.
        self.assertEqual(ps.count("%%Page: shared-S"), 8)
        self.assertEqual(ps.count("showpage"), 8)
        self.assertIn("independent tail blank", ps)
        with tempfile.TemporaryDirectory() as folder:
            with ZipFile(export_shared(run, Path(folder) / "mixed.zip")) as archive:
                manifest = json.loads(archive.read("shared-manifest.json"))
        brief = next(v for v in manifest["volumes"] if v["job"] == "Brief Log")
        full = next(v for v in manifest["volumes"] if v["job"] == "Full Log")
        self.assertEqual(len(brief["signatures"]), 1)
        self.assertEqual(len(full["signatures"]), 2)
        shipping = {item["volume"]: item for item in manifest["shipping"]}
        # The short volume's single signature still occupies both physical sheets;
        # only its blank second sheet carries no cut pieces.
        self.assertEqual(len(shipping["Brief Log"]["pieces"]), 2)
        brief_cuts = [cut for piece in shipping["Brief Log"]["pieces"] for cut in piece["cut_pieces"]]
        self.assertEqual({cut["logical_page"] for cut in brief_cuts}, {1, 2, 3})
        self.assertEqual(len(shipping["Full Log"]["pieces"]), 4)
        full_cuts = [cut for piece in shipping["Full Log"]["pieces"] for cut in piece["cut_pieces"]]
        self.assertEqual({cut["logical_page"] for cut in full_cuts}, set(range(1, 12)))


if __name__ == "__main__":
    unittest.main()
