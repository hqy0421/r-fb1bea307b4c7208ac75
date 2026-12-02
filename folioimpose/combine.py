"""Gang-run pairing of two short jobs that share one physical press sheet.

Two jobs may share a press sheet only when they print on identical stock
(same dimensions, edge allowance and turnover) and use the same signature
capacity. Each job keeps its own signatures, padding and proof history; the
shared run adds a second, combined sign-off that covers both jobs' artwork,
imposition, print sides and trim geometry. Editing either job changes the
combined fingerprint, so a previously approved shared sheet can never be
re-issued after either volume moves near its trim line.
"""

from dataclasses import dataclass

from .manuscript import identifier
from .proofs import canonical, fingerprint


def combined_digest(left, right):
    """Fingerprint every physical side of both volumes on the shared sheet."""
    from hashlib import sha256

    payload = [
        {"job": left.name, "signatures": [signature.snapshot() for signature in left.layout]},
        {"job": right.name, "signatures": [signature.snapshot() for signature in right.layout]},
    ]
    return sha256(canonical(payload)).hexdigest()


@dataclass(frozen=True)
class SharedFinding:
    volume: str
    signature: int | None
    message: str


@dataclass(frozen=True)
class SharedApproval:
    """Sign-off of the combined imposition for one physical press sheet."""

    left_name: str
    right_name: str
    signer: str
    digest: str

    @classmethod
    def sign(cls, run, signer):
        return cls(run.left.name, run.right.name, identifier(signer, "signer"), run.digest)


class SharedRun:
    """Two jobs imposed together onto one shared physical press sheet."""

    def __init__(self, left, right):
        if left.name == right.name:
            raise ValueError("Shared runs need distinct volume names for cut-apart identification")
        if left.stock != right.stock:
            raise ValueError("Shared runs require identical stock, dimensions, allowance and turnover")
        if left.capacity != right.capacity:
            raise ValueError("Shared runs require the same signature capacity")
        self.left, self.right = left, right
        self.approval = None

    @property
    def digest(self):
        # Recomputed on every access so an edit to either job immediately
        # invalidates any combined sign-off taken against the earlier layout.
        return combined_digest(self.left, self.right)

    @property
    def volumes(self):
        return (self.left, self.right)

    def sign(self, signer):
        """Record the shared paper, print-side and trim sign-off."""
        if self.individual_findings():
            raise ValueError("Both volumes must hold current signed proofs before the shared sheet is signed")
        self.approval = SharedApproval.sign(self, signer)
        return self.approval

    def individual_findings(self):
        from .output import preflight

        findings = []
        for job in self.volumes:
            findings.extend(
                SharedFinding(job.name, item.signature, item.message) for item in preflight(job)
            )
        return tuple(findings)

    def shared_findings(self):
        if self.approval is None:
            return (SharedFinding(None, None, "Shared press sheet needs a combined sign-off"),)
        if self.approval.digest != self.digest:
            return (SharedFinding(
                None, None,
                "A volume changed near the trim line: the approved shared sheet is superseded and cannot be re-issued",
            ),)
        return ()

    def findings(self):
        # Individual proofs are checked first; the shared gate is evaluated
        # only once both volumes are independently signed and fit the stock.
        individual = self.individual_findings()
        return individual if individual else self.shared_findings()

    def is_release_ready(self):
        return not self.findings()

    def signature_digests(self):
        return {
            job.name: tuple(fingerprint(signature) for signature in job.layout)
            for job in self.volumes
        }
