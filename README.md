# FolioImpose

A desktop workbench for imposing an approved manuscript into nested single-fold booklets. The bundled job and artwork are synthetic. The app uses Python 3.11 and the standard library. Install Tk with your Python distribution if it is packaged separately (for example, `python3-tk` on Debian). Run from the repository root.

```text
python -B -m folioimpose
python -B -m unittest discover -s tests -v
```

A graphical desktop is required for the app. The tests run without a display or network.

## Review and release the sample

1. Select **Tide Window** in the approved manuscript. It belongs to signature 1, sheet 2, front right. Switch to **Back** and **Folded** to inspect the reverse and the binding order.
2. Use **Sign signature** for signature 1 and signature 2. The latter contains logical pages 9–11 followed by five padding slots.
3. Select logical page 3 and use **Replace selected page** with `samples/tide-window-r2.json`. Page 3 remains in front right on the second sheet. Signature 1 requires a new proof. Signature 2 keeps its approval. **Proof history** opens the original signed artwork and paper geometry. **Current layout** returns to the live project.
4. Sign signature 1 again, review **Preflight**, then choose **Export press package**. The resulting ZIP contains artwork in `imposed.ps` and the associated signed geometry in `manifest.json`. Save the working state with **Save as** and reopen the JSON project later.
5. The alternate material `samples/wide-tide-map-r3.json` exceeds its printable panel and causes preflight to block approval and export. **Paper & fold** lets you change dimensions, edge allowance, device turnover and signature capacity.

## Project and press conventions

- V1 JSON projects embed the logical pages, current stock, signed history and the active approval digests. `samples/field-notes-v1-proof-history.json` is a V1 fixture with an active signature 2 proof and a superseded signature 1 proof after changing p03 to r2.
- The device convention starts with the laid-flat front face, origin at top left. Long turnover uses a vertical flip axis. Short turnover uses the horizontal flip axis, so viewing the reverse uses swapped slots and 180° artwork rotation relative to long turnover.
- Printed artwork is synthetic printable ASCII. The PostScript emits each sheet's front then back at media size. Feed orientation follows the manifest's turnover setting. Review duplex and media setup with the press operator.
- The sheet's fold bisects the stock. Trim is centered in the printable half after accounting for the outside allowance. The manifest uses top-left millimetres. PostScript converts them to bottom-left coordinates in printer points.
- Each binding slot appears once on a physical side. Unused end slots are padding. An edit invalidates each changed signature until it is signed again. The last approved artwork remains available in proof history, including after saving and reopening.

## Gang-run two jobs onto one shared press sheet

Two short jobs that print on the same stock can share one physical press sheet. The headless API lives in `folioimpose.combine` and `folioimpose.output`; `tests/test_shared_press_sheet.py` exercises every rule.

```python
from folioimpose.combine import SharedRun
from folioimpose.output import export_shared

run = SharedRun(left_job, right_job)          # raises unless stock, turnover and capacity match
for job in run.volumes:                       # each volume is proofed independently
    for signature in job.layout:
        job.sign(signature.number, f"{job.name} proof")
run.sign("Combined press lead")               # shared paper, print-side and trim sign-off
export_shared(run, "shared-press.zip")
```

Shared-sheet invariants:

- **Eligibility.** A `SharedRun` only forms when both jobs use an identical `Stock` (name, dimensions, edge allowance, turnover) and the same signature capacity, and carry distinct volume names so cut-apart copies stay identifiable.
- **Independent proofing, combined release.** Each job keeps its own signatures, proof history and tail padding. The shared sheet cannot be signed until every current signature in both volumes holds its own signed proof, and cannot be exported until the combined `SharedApproval` is also recorded.
- **Same page numbers stay traceable.** Both volumes may contain the same logical page IDs and numbers. Every manifest placement and the printed corner badge names its own `volume`, signature number and logical page, so a page is always traceable back to its own booklet after cutting.
- **Independent real pages and tail blanks.** Slots are never merged. A shorter volume simply contributes no panels on later sheets; the PostScript marks those sides as its independent tail blank while the longer volume keeps printing.
- **One side, once.** `shared-imposed.ps` emits each physical side as a single PostScript page containing both volumes' panels; no side is rendered twice.
- **Cut and shipping boundaries.** `shared-manifest.json` carries a `cut_boundary` note and a per-volume `shipping` list enumerating the cut pieces and sides that belong to each volume.
- **A near-trim edit voids the shared sheet.** Editing either volume changes the combined fingerprint (`combined_digest`). The untouched volume's individual signed proof remains reviewable, but the previous `SharedApproval` becomes superseded and `export_shared` refuses to re-issue the shared sheet (without overwriting any earlier package) until the edited volume is re-proved and the shared sheet is signed again.

