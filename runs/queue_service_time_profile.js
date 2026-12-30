import http from "k6/http";
import exec from "k6/execution";
import { Counter, Rate, Trend } from "k6/metrics";

const targetUrl = __ENV.TARGET_URL;
const runId = __ENV.RUN_ID;
const outputDir = __ENV.OUTPUT_DIR;
const phases = JSON.parse(__ENV.PHASES_JSON || '[{"name":"preflight","start_seconds":0,"duration_seconds":1,"rate_per_second":1,"expected_requests":1}]');
const profileName = __ENV.PROFILE || "unconfigured";
const scheduleHash = __ENV.SCHEDULE_HASH || "";
const acceptedJobs = new Counter("accepted_jobs");
const nonAcceptedResponses = new Counter("non_accepted_responses");
const transportErrors = new Counter("transport_errors");
const requestAttemptsStarted = new Counter("request_attempts_started");
const requestAttemptsCompleted = new Counter("request_attempts_completed");
const offeredRequestEvent = new Trend("offered_request_event");
const scheduleActivationEvent = new Trend("schedule_activation_event");
const runtimeClockExchange = new Counter("runtime_clock_exchange");
const workloadRequestDuration = new Trend("workload_request_duration", true);
const workloadRequestFailed = new Rate("workload_request_failed");

function recordClockExchange(response, phase, sequence, sendNs, receiveNs, method) {
  if (!response || !response.headers["X-App-Clock-Domain"]) return;
  runtimeClockExchange.add(1, {
    run_id: runId, phase, exchange_sequence: String(sequence),
    generator_clock_domain_id: `k6:${runId}:test-run`,
    generator_send_monotonic_ns: String(sendNs),
    generator_receive_monotonic_ns: String(receiveNs),
    app_clock_domain_id: response.headers["X-App-Clock-Domain"],
    app_receive_before_monotonic_ns: response.headers["X-App-Receive-Before-Monotonic-Ns"],
    app_receive_after_monotonic_ns: response.headers["X-App-Receive-After-Monotonic-Ns"],
    app_response_before_monotonic_ns: response.headers["X-App-Response-Before-Monotonic-Ns"],
    app_response_after_monotonic_ns: response.headers["X-App-Response-After-Monotonic-Ns"],
    calibration_method: method,
  });
}

function boundaryCalibration(phase, sequence) {
  const calibrationUrl = targetUrl.replace(/\/jobs$/, "/clock-calibration");
  if (calibrationUrl === targetUrl) throw new Error("Expected a /jobs target URL.");
  const sendNs = Math.round(exec.instance.currentTestRunDuration * 1_000_000);
  const response = http.get(calibrationUrl, { tags: { measurement: "calibration" } });
  const receiveNs = Math.round(exec.instance.currentTestRunDuration * 1_000_000);
  if (response && response.status === 200) {
    recordClockExchange(response, phase, sequence, sendNs, receiveNs,
      "dedicated_boundary_probe_round_trip");
  }
}

const sharedCounterEnabled = __ENV.SDMODELER_SHARED_COUNTER === "1";
const calibrationLeadSeconds = sharedCounterEnabled ? 0 : 1.5;
const horizonSeconds = Math.ceil(Math.max(...phases.map(
  (phase) => phase.end_seconds ?? (phase.start_seconds + phase.duration_seconds)
)));

function captureGeneratorClock() {
  const wallBeforeMs = Date.now();
  const monotonicBeforeNs = Math.round(exec.instance.currentTestRunDuration * 1_000_000);
  const monotonicAfterNs = Math.round(exec.instance.currentTestRunDuration * 1_000_000);
  const wallAfterMs = Date.now();
  return { wallBeforeMs, wallAfterMs, monotonicBeforeNs, monotonicAfterNs };
}

export const options = {
  discardResponseBodies: true,
  summaryTrendStats: ["avg", "min", "med", "max", "p(95)"],
  scenarios: { ...Object.fromEntries(
    phases.map((phase) => [
      phase.name,
      {
        executor: "constant-arrival-rate",
        startTime: `${calibrationLeadSeconds + phase.start_seconds}s`,
        duration: `${phase.duration_seconds}s`,
        rate: phase.rate_per_second,
        timeUnit: "1s",
        preAllocatedVUs: 10,
        maxVUs: 30,
      },
    ]),
  ),
    ...(!sharedCounterEnabled ? { calibration_pre: { executor: "per-vu-iterations", vus: 1, iterations: 3,
      startTime: "0s", maxDuration: "1s", gracefulStop: "0s" },
    calibration_post: { executor: "per-vu-iterations", vus: 1, iterations: 3,
      startTime: `${calibrationLeadSeconds + horizonSeconds + 0.1}s`,
      maxDuration: "5s", gracefulStop: "0s" } } : {}),
  },
};

function metricValue(data, metricName, valueName) {
  const metric = data.metrics[metricName];
  if (!metric || !metric.values || metric.values[valueName] === undefined) {
    return null;
  }
  return metric.values[valueName];
}

function metricValueOrZero(data, metricName, valueName) {
  const value = metricValue(data, metricName, valueName);
  return value === null ? 0 : value;
}

export default function () {
  const phase = exec.scenario.name;
  const iteration = exec.scenario.iterationInTest;
  if (phase === "calibration_pre" || phase === "calibration_post") {
    boundaryCalibration(phase, iteration);
    return;
  }
  const phaseSchedule = phases.find((item) => item.name === phase);
  const jobId = `${runId}-${phase}-${iteration}`;
  if (!phaseSchedule) {
    throw new Error(`No configured schedule entry for phase ${phase}.`);
  }
  if (iteration === 0) {
    const observation = captureGeneratorClock();
    let sharedCounterTags = {};
    if (__ENV.SDMODELER_SHARED_COUNTER === "1") {
      const nativeStart = exec.scenario.sharedCounterStart;
      if (!nativeStart || !__ENV.SDMODELER_COUNTER_DOMAIN) {
        throw new Error("The pinned shared-counter k6 build and domain are required.");
      }
      sharedCounterTags = {
        shared_counter_domain_id: __ENV.SDMODELER_COUNTER_DOMAIN,
        shared_counter_before_ticks: nativeStart.before,
        shared_counter_after_ticks: nativeStart.after,
        shared_counter_frequency_hz: nativeStart.frequency,
      };
    }
    scheduleActivationEvent.add(exec.scenario.startTime, {
      run_id: runId,
      profile: profileName,
      schedule_hash: scheduleHash,
      phase,
      generator_clock_domain_id: `k6:${runId}:unix`,
      generator_monotonic_domain_id: `k6:${runId}:test-run`,
      origin_observation_wall_before_ms: String(observation.wallBeforeMs),
      origin_observation_wall_after_ms: String(observation.wallAfterMs),
      origin_observation_monotonic_before_ns: String(observation.monotonicBeforeNs),
      origin_observation_monotonic_after_ns: String(observation.monotonicAfterNs),
      origin_precision_ns: "1000000",
      ...sharedCounterTags,
    });
  }
  const calibrationRequested =
    !sharedCounterEnabled && Number.isInteger(phaseSchedule.rate_per_second)
    && phaseSchedule.rate_per_second > 0
    && iteration % phaseSchedule.rate_per_second === 0;
  const payload = JSON.stringify({
    run_id: runId,
    job_id: jobId,
    submitted_at: new Date().toISOString(),
    job_type: "cpu",
  });
  offeredRequestEvent.add(exec.instance.currentTestRunDuration, {
    job_id: jobId,
    phase,
    producer_id: `k6:${runId}:vu-${exec.vu.idInInstance}`,
    producer_sequence: String(exec.vu.iterationInInstance + 1),
    clock_domain_id: `k6:${runId}:test-run`,
    offered_at_utc: new Date().toISOString(),
  });
  const generatorSendMonotonicNs = calibrationRequested
    ? Math.round(exec.instance.currentTestRunDuration * 1_000_000)
    : null;
  const headers = { "Content-Type": "application/json" };
  if (calibrationRequested) {
    headers["X-Clock-Calibration"] = "1";
  }
  requestAttemptsStarted.add(1);
  const response = http.post(targetUrl, payload, {
    headers,
    tags: { phase, measurement: "workload" },
  });
  const generatorReceiveMonotonicNs = calibrationRequested
    ? Math.round(exec.instance.currentTestRunDuration * 1_000_000)
    : null;
  if (response && response.timings) workloadRequestDuration.add(response.timings.duration);
  workloadRequestFailed.add(!response || response.status < 200 || response.status >= 400);
  if (calibrationRequested) {
    recordClockExchange(response, phase, iteration, generatorSendMonotonicNs,
      generatorReceiveMonotonicNs, "sampled_existing_post_round_trip");
  }
  requestAttemptsCompleted.add(1);
  if (!response || response.status === 0) {
    transportErrors.add(1);
  } else if (response.status === 202) {
    acceptedJobs.add(1);
  } else {
    nonAcceptedResponses.add(1);
  }
}

export function handleSummary(data) {
  const droppedIterations = metricValueOrZero(data, "dropped_iterations", "count");
  const requestsCompleted = metricValueOrZero(data, "request_attempts_completed", "count");
  const summary = {
    run_id: runId,
    profile: profileName,
    schedule_hash: scheduleHash,
    phases,
    workload_origin_events: metricValueOrZero(data, "schedule_activation_event", "count"),
    runtime_clock_exchanges: metricValueOrZero(data, "runtime_clock_exchange", "count"),
    expected_requests: phases.reduce((total, phase) => total + phase.expected_requests, 0),
    iterations_completed: metricValueOrZero(data, "iterations", "count"),
    requests_completed: requestsCompleted,
    request_attempts_started: metricValueOrZero(data, "request_attempts_started", "count"),
    request_attempts_completed: metricValueOrZero(data, "request_attempts_completed", "count"),
    dropped_iterations: droppedIterations,
    outcomes: {
      accepted: metricValueOrZero(data, "accepted_jobs", "count"),
      non_accepted_responses: metricValueOrZero(data, "non_accepted_responses", "count"),
      transport_errors: metricValueOrZero(data, "transport_errors", "count"),
      http_failure_rate: metricValueOrZero(data, "workload_request_failed", "rate"),
    },
    latency_ms: {
      count: requestsCompleted,
      mean: metricValue(data, "workload_request_duration", "avg"),
      median: metricValue(data, "workload_request_duration", "med"),
      p95: metricValue(data, "workload_request_duration", "p(95)"),
      max: metricValue(data, "workload_request_duration", "max"),
    },
  };
  const separator = outputDir.endsWith("/") || outputDir.endsWith("\\") ? "" : "/";
  return {
    [`${outputDir}${separator}k6-summary.json`]: JSON.stringify(summary, null, 2),
  };
}
