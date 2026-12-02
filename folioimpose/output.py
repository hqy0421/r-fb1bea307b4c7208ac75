"""Preflight and deterministic two-sided PostScript production packages."""

from dataclasses import asdict, dataclass
import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from .imposition import placement_record, trim_fits
from .job import atomic_write
from .proofs import fingerprint


@dataclass(frozen=True)
class Finding:
    signature: int
    message: str


def preflight(job):
    issues = []
    for signature in job.layout:
        if job.approval_for(signature) is None:
            issues.append(Finding(signature.number, "Current layout needs a signed proof"))
        for sheet in signature.sheets:
            for side in ("front", "back"):
                for placement in getattr(sheet, side):
                    if not trim_fits(placement, signature.stock):
                        page = placement.slot.number
                        issues.append(Finding(signature.number, f"Sheet {sheet.number} {side} {placement.panel}: page {page} trim exceeds the printable panel"))
    return tuple(issues)


def ps_string(value):
    escaped = value.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"({escaped})"


def slug(value):
    return "-".join(part for part in "".join(ch if ch.isalnum() else " " for ch in value).split())


def render_panel(placement, sheet_height, badge=None):
    rect = placement.trim
    if rect is None:
        return []
    page = placement.slot.page
    bottom = sheet_height - rect.y - rect.height
    w, h = rect.width, rect.height
    inset = min(w, h) * 0.08
    return [
        "gsave", f"{rect.x:g} {bottom:g} translate",
        *([f"{w:g} {h:g} translate 180 rotate"] if placement.rotation else []),
        f"0 0 {w} {h} rectclip",
        "0.96 setgray", f"0 0 {w} {h} rectfill",
        "0.22 0.38 0.32 setrgbcolor", f"0 {h * 0.82:g} {w} {h * 0.18:g} rectfill",
        "1 setgray", f"/Helvetica-Bold findfont {min(w, h) * 0.065:g} scalefont setfont",
        f"{inset:g} {h * 0.89:g} moveto {ps_string(page.title)} show",
        "0 setgray", f"/Helvetica findfont {min(w, h) * 0.041:g} scalefont setfont",
        *[f"{inset:g} {h * (0.73 - idx * 0.063):g} moveto {ps_string(line)} show"
          for idx, line in enumerate(page.lines)],
        f"{inset:g} {inset:g} moveto {ps_string((badge + ' ' if badge else '') + str(placement.slot.number))} show",
        "grestore",
        f"0 setgray 0.18 setlinewidth {rect.x:g} {bottom:g} {w} {h} rectstroke",
    ]


def postscript(layout):
    sheet_count = sum(len(signature.sheets) for signature in layout)
    lines = ["%!PS-Adobe-3.0", "%%Creator: FolioImpose", f"%%Pages: {sheet_count * 2}", "%%EndComments"]
    ordinal = 0
    for signature in layout:
        stock = signature.stock
        for sheet in signature.sheets:
            for side in ("front", "back"):
                ordinal += 1
                points = 72 / 25.4
                lines.extend([
                    f"%%Page: S{signature.number}-{sheet.number}-{side} {ordinal}",
                    f"<< /PageSize [{stock.width * points:.6f} {stock.height * points:.6f}] >> setpagedevice",
                    "gsave", f"{points:.12f} dup scale",
                ])
                for placement in getattr(sheet, side):
                    lines.extend(render_panel(placement, stock.height))
                lines.extend(["grestore", "showpage"])
    return ("\n".join([*lines, "%%EOF"]) + "\n").encode("ascii")


def manifest(job):
    signatures = []
    for signature in job.layout:
        approval = job.approval_for(signature)
        signatures.append({
            "number": signature.number, "first_logical_page": signature.first,
            "stock": asdict(signature.stock),
            "layout_sha256": fingerprint(signature), "signed_by": approval.signer,
            "sheets": [
                {
                    "number": sheet.number,
                    **{side: [placement_record(p) for p in getattr(sheet, side)] for side in ("front", "back")},
                }
                for sheet in signature.sheets
            ],
        })
    return {"format": 1, "job": job.name, "coordinates": "top-left millimetres", "signatures": signatures}


def volume_manifest(job):
    """Signature geometry with each proof's signer, or null while unsigned."""
    signatures = []
    for signature in job.layout:
        approval = job.approval_for(signature)
        signatures.append({
            "number": signature.number, "first_logical_page": signature.first,
            "stock": asdict(signature.stock),
            "layout_sha256": fingerprint(signature),
            "signed_by": approval.signer if approval is not None else None,
            "sheets": [
                {
                    "number": sheet.number,
                    **{side: [placement_record(p) for p in getattr(sheet, side)] for side in ("front", "back")},
                }
                for sheet in signature.sheets
            ],
        })
    return signatures


def export_job(job, target):
    findings = preflight(job)
    if findings:
        raise ValueError("\n".join(f"Signature {item.signature}: {item.message}" for item in findings))
    target = Path(target)
    package = io.BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in (
            ("imposed.ps", postscript(job.layout)),
            ("manifest.json", json.dumps(manifest(job), ensure_ascii=False, indent=2).encode("utf-8") + b"\n"),
        ):
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    atomic_write(target, package.getvalue())
    return target


def shared_postscript(run):
    """Render every physical side exactly once for both gang-run volumes.

    The longer volume supplies the shared sheet count; signatures the shorter
    volume does not have simply contribute no panels, leaving its tail blank.
    """
    left, right = run.left, run.right
    signature_count = max(len(left.layout), len(right.layout))
    side_count = sum(
        max(len(left.layout[index].sheets) if index < len(left.layout) else 0,
            len(right.layout[index].sheets) if index < len(right.layout) else 0)
        for index in range(signature_count)
    )
    lines = [
        "%!PS-Adobe-3.0", "%%Creator: FolioImpose SharedRun",
        f"%%Title: {left.name} + {right.name}", f"%%Pages: {side_count * 2}", "%%EndComments",
    ]
    ordinal = 0
    points = 72 / 25.4
    for index in range(signature_count):
        left_signature = left.layout[index] if index < len(left.layout) else None
        right_signature = right.layout[index] if index < len(right.layout) else None
        stock = (left_signature or right_signature).stock
        sheet_count = max(
            len(left_signature.sheets) if left_signature else 0,
            len(right_signature.sheets) if right_signature else 0,
        )
        for sheet_number in range(1, sheet_count + 1):
            for side in ("front", "back"):
                ordinal += 1
                lines.extend([
                    f"%%Page: shared-S{index + 1}-{sheet_number}-{side} {ordinal}",
                    f"<< /PageSize [{stock.width * points:.6f} {stock.height * points:.6f}] >> setpagedevice",
                    "gsave", f"{points:.12f} dup scale",
                    f"% shared physical side: {left.name} and {right.name} {side}",
                ])
                for job, signature in ((left, left_signature), (right, right_signature)):
                    lines.append(f"% volume: {job.name}")
                    if signature is None or sheet_number > len(signature.sheets):
                        lines.append(f"% volume {job.name}: no sheets here (independent tail blank)")
                        continue
                    sheet = signature.sheets[sheet_number - 1]
                    for placement in getattr(sheet, side):
                        lines.extend(render_panel(placement, stock.height, badge=slug(job.name)))
                lines.extend(["grestore", "showpage"])
    return ("\n".join([*lines, "%%EOF"]) + "\n").encode("ascii")


def shared_manifest(run):
    left, right = run.volumes
    approval = run.approval
    volumes = []
    shipping = []
    for position, job in enumerate((left, right), start=1):
        volumes.append({
            "position": position,
            "job": job.name,
            "signatures": volume_manifest(job),
        })
        pieces = [
            {
                "signature": signature.number,
                "sheet": sheet.number,
                "sides": ("front", "back"),
                "cut_pieces": [
                    {"volume": job.name, "signature": signature.number, "panel": placement.panel,
                     "logical_page": placement.slot.number}
                    for side in ("front", "back")
                    for placement in getattr(sheet, side)
                    if placement.slot.page is not None
                ],
            }
            for signature in job.layout
            for sheet in signature.sheets
        ]
        shipping.append({"volume": job.name, "pieces": pieces})
    return {
        "format": 2,
        "release": "shared_press_sheet",
        "job": f"{left.name} + {right.name}",
        "coordinates": "top-left millimetres",
        "shared_stock": asdict(left.stock),
        "shared_sha256": run.digest,
        "shared_signed_by": approval.signer if approval else None,
        "cut_boundary": "After printing and folding, split the shared sheet on the fold between the two volumes; each volume keeps its own signatures, trim and tail padding.",
        "volumes": volumes,
        "shipping": shipping,
    }


def export_shared(run, target):
    findings = run.findings()
    if findings:
        raise ValueError("\n".join(
            (f"Volume {item.volume}: " if item.volume else "Shared sheet: ")
            + (f"signature {item.signature}: " if item.signature else "")
            + item.message
            for item in findings
        ))
    target = Path(target)
    package = io.BytesIO()
    with ZipFile(package, "w", compression=ZIP_DEFLATED) as archive:
        for name, data in (
            ("shared-imposed.ps", shared_postscript(run)),
            ("shared-manifest.json",
             json.dumps(shared_manifest(run), ensure_ascii=False, indent=2).encode("utf-8") + b"\n"),
        ):
            archive.writestr(ZipInfo(name), data, compress_type=ZIP_DEFLATED)
    atomic_write(target, package.getvalue())
    return target
