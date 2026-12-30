"""Public offline client records and errors."""

from dataclasses import dataclass
from typing import Protocol


class OfflineClientError(Exception):
    """An offline client operation could not be completed."""


class JournalError(OfflineClientError):
    """The journal could not be read or updated safely."""


class OperationConflictError(OfflineClientError):
    """An operation ID is already bound to a different report source."""


class SyncError(OfflineClientError):
    """A transport could not confirm delivery. The batch can be retried."""


class ProtocolError(OfflineClientError):
    """A receiver response did not meet the sync contract."""


@dataclass(frozen=True)
class OperationEvidence:
    device_id: str
    operation_id: str
    sequence: int
    started_ns: int
    finished_ns: int
    elapsed_ns: int
    outcome: str
    digest: str | None
    error_code: str | None


@dataclass(frozen=True)
class ClockObservation:
    observed_ns: int
    verified_from_ns: int
    verified_until_ns: int
    skew_ns: int


@dataclass(frozen=True)
class Receipt:
    device_id: str
    operation_id: str
    sequence: int
    digest: str | None
    receipt_id: str
    receipt_ns: int
    clock: ClockObservation | None = None


@dataclass(frozen=True)
class RecordedOperation:
    evidence: OperationEvidence
    receipt: Receipt | None = None

    @property
    def operation_id(self) -> str:
        return self.evidence.operation_id

    @property
    def status(self) -> str:
        return 'synced' if self.receipt is not None else 'pending'

    @property
    def verified_clock_skew_ns(self) -> int | None:
        clock = self.receipt.clock if self.receipt else None
        if clock and (
            clock.verified_from_ns <= self.evidence.started_ns
            <= self.evidence.finished_ns <= clock.verified_until_ns
        ):
            return clock.skew_ns
        return None


@dataclass(frozen=True)
class SyncRejection:
    operation_id: str
    code: str


@dataclass(frozen=True)
class SyncResponse:
    receipts: tuple[Receipt, ...] = ()
    rejected: tuple[SyncRejection, ...] = ()


@dataclass(frozen=True)
class SyncResult:
    attempted: int
    synced: int
    remaining: int
    rejected: tuple[SyncRejection, ...] = ()
    error: str | None = None


class SyncTransport(Protocol):
    """Send a batch and return the receiver's durable acknowledgments."""

    def send(self, operations: tuple[OperationEvidence, ...]) -> SyncResponse: ...
