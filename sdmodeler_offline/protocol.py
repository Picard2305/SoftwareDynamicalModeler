"""Version 1 sync wire format and receipt validation."""

import re

from .models import ClockObservation, ProtocolError, Receipt, SyncRejection, SyncResponse


MAX_BATCH = 100
MAX_BYTES = 256 * 1024
MAX_INTEGER = 2**63 - 1
IDENTIFIER = re.compile(r'[A-Za-z0-9._:-]{1,100}')
CODE = re.compile(r'[a-z][a-z0-9_]{0,31}')


def is_identifier(value):
    return isinstance(value, str) and IDENTIFIER.fullmatch(value) is not None


def parse_receipt(data):
    if not isinstance(data, dict):
        raise ProtocolError('Invalid receipt envelope')
    fields = dict(data)
    clock = fields.pop('clock', None)
    try:
        return Receipt(**fields, clock=None if clock is None else ClockObservation(**clock))
    except TypeError as error:
        raise ProtocolError('Invalid receipt envelope') from error


def parse_response(data):
    if (
        not isinstance(data, dict)
        or data.keys() != {'version', 'receipts', 'rejected'}
        or type(data['version']) is not int
        or data['version'] != 1
        or not isinstance(data['receipts'], list)
        or not isinstance(data['rejected'], list)
        or len(data['receipts']) + len(data['rejected']) > MAX_BATCH
    ):
        raise ProtocolError('Invalid sync response envelope')
    try:
        return SyncResponse(
            tuple(map(parse_receipt, data['receipts'])),
            tuple(SyncRejection(**entry) for entry in data['rejected']),
        )
    except TypeError as error:
        raise ProtocolError('Invalid rejection envelope') from error


def validate_response(response, operations):
    if (
        not isinstance(response, SyncResponse)
        or not isinstance(response.receipts, tuple)
        or not isinstance(response.rejected, tuple)
        or len(response.receipts) + len(response.rejected) > len(operations)
    ):
        raise ProtocolError('Invalid sync response')
    unconfirmed = {operation.operation_id: operation for operation in operations}
    receipt_ids = set()
    for receipt in response.receipts:
        if not isinstance(receipt, Receipt) or not is_identifier(receipt.operation_id):
            raise ProtocolError('Invalid receipt identity')
        operation = unconfirmed.pop(receipt.operation_id, None)
        if (
            operation is None
            or receipt.device_id != operation.device_id
            or type(receipt.sequence) is not int
            or receipt.sequence != operation.sequence
            or receipt.digest != operation.digest
            or not is_identifier(receipt.receipt_id)
            or receipt.receipt_id in receipt_ids
            or type(receipt.receipt_ns) is not int
            or not 0 < receipt.receipt_ns <= MAX_INTEGER
        ):
            raise ProtocolError('Receipt does not match a submitted operation')
        receipt_ids.add(receipt.receipt_id)
        if receipt.clock is not None:
            validate_clock(receipt.clock, receipt.receipt_ns)
    for rejection in response.rejected:
        if (
            not isinstance(rejection, SyncRejection)
            or not is_identifier(rejection.operation_id)
            or unconfirmed.pop(rejection.operation_id, None) is None
            or not isinstance(rejection.code, str)
            or not CODE.fullmatch(rejection.code)
        ):
            raise ProtocolError('Invalid operation rejection')


def validate_clock(clock, receipt_ns):
    if not isinstance(clock, ClockObservation) or any(type(value) is not int for value in (
        clock.observed_ns, clock.verified_from_ns, clock.verified_until_ns, clock.skew_ns,
    )):
        raise ProtocolError('Invalid clock observation')
    if (
        not 0 <= clock.verified_from_ns <= clock.verified_until_ns
        or not 0 < clock.observed_ns <= receipt_ns
        or clock.verified_until_ns > MAX_INTEGER
        or abs(clock.skew_ns) > MAX_INTEGER
        or clock.verified_until_ns - clock.skew_ns > clock.observed_ns
    ):
        raise ProtocolError('Invalid clock observation bounds')
