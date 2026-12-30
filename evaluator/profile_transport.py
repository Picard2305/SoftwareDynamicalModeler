"""OTLP log serialization and binding for workload profiles."""

from functools import partial
import json
import time

from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest

from evaluator import profiles
from pilot.telemetry import CaptureBackend, read_capture


def batch_for(profile, environment, records):
    batch = ExportLogsServiceRequest()
    resource = batch.resource_logs.add()
    for key, value in [('service.name', profile), ('deployment.environment.name', environment)]:
        resource.resource.attributes.add(key=key).value.string_value = value
    scope = resource.scope_logs.add()
    scope.scope.name, scope.scope.version = profiles.SCOPE, profiles.VERSION
    for row in records:
        log = scope.log_records.add(event_name=row['kind'], time_unix_nano=row['event_ns'],
                                    observed_time_unix_nano=row['observed_ns'])
        log.body.string_value = json.dumps(row, separators=(',', ':'), sort_keys=True)
    return batch


def encode(profile, environment, records):
    return batch_for(profile, environment, records).SerializeToString()


def read_profile_capture(path, profile, environment):
    return read_capture(path, decode=partial(profiles.decode, expected_profile=profile,
                                             environment=environment))


class ManagedCapture(CaptureBackend):
    """Validate source-bound records and rebuild the export before any capture write."""

    def __init__(self, path, port, profile, environment, operations):
        if profile not in profiles.TYPES or not profiles.identifier(environment):
            raise ValueError('Invalid managed capture identity')
        self.profile = profile
        self.environment = environment
        self.operations = operations
        super().__init__(path, port)

    def append_batch(self, batch):
        clean, rejected = [], 0
        for resource in batch.resource_logs:
            for scope in resource.scope_logs:
                for log in scope.log_records:
                    try:
                        clean.append(profiles.decode(resource.resource, scope.scope, log,
                                                     self.profile, self.environment))
                    except (TypeError, KeyError, ValueError):
                        rejected += 1
        if clean:
            super().append_batch(batch_for(self.profile, self.environment, clean))
        self.operations.ingress(accepted=len(clean), rejected=rejected, now=time.time_ns())
        return rejected
