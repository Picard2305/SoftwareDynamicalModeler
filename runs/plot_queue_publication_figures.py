"""Generate publication figures for the held-out queueing study.

Run from the repository root with:
    python runs/plot_queue_publication_figures.py

The script reuses the archived run records and the study analyzer's model
fitting and integration routines. It writes PNG previews and vector PDFs to
``runs/figures``.
"""

from __future__ import annotations

import argparse
import csv
from pathlib import Path
from types import SimpleNamespace

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import analyze_queue_new_arrival_study as analysis


PROFILE_ORDER = ("a", "b", "c")
PROFILE_LABELS = {"a": "Profile A", "b": "Profile B", "c": "Profile C"}
MODEL_SPECS = (
    ("reflected_train_estimated_capacity", "Reflected, training capacity", "#0072B2", "-"),
    ("reflected_configured_capacity_reference", "Reflected, configured capacity", "#56B4E9", "--"),
    ("sparse_nonnegative_projection", "Sparse, projected", "#D55E00", "-"),
    ("sparse_unconstrained", "Sparse, unconstrained", "#CC79A7", "-"),
    ("empty_queue_baseline", "Empty-queue baseline", "#555555", ":"),
)


def fit_study_model():
    training = [analysis.load_run(run_id) for run_id in analysis.training_run_ids]
    theta, dx = analysis.make_training_arrays([item["frame"] for item in training])
    optimizer = analysis.build_optimizer(analysis.config.optimizer, analysis.sparsity_threshold)
    optimizer.fit(theta, dx)
    return SimpleNamespace(
        coefficients=np.asarray(optimizer.coef_),
        x_variables=["QueueDepth"],
        u_variables=["ArrivalRate"],
    )


def predict_all(model, run_data, service_capacity):
    """Recreate the five forecast paths using the analyzer's conventions."""
    actual = run_data["frame"]["QueueDepth"].to_numpy(dtype=float)
    arrival_rate = run_data["frame"]["ArrivalRate"].to_numpy(dtype=float)
    sample_times = run_data["sample_times"]
    dt = float(sample_times[1] - sample_times[0])

    # Endpoint-indexed arrays are shifted so the step ending at t_k uses
    # the offered rate on [t_{k-1}, t_k).
    interval_rate = np.concatenate(([arrival_rate[0]], arrival_rate[:-1]))
    unconstrained = analysis.simulate_forward(
        model,
        np.array([0.0]),
        interval_rate.reshape(-1, 1),
        dt,
        analysis.config.feature_library,
    )[:, 0]

    projected = np.zeros_like(actual)

    def derivative(queue_depth, rate):
        row = analysis.build_feature_row(
            np.array([queue_depth], dtype=float),
            np.array([rate], dtype=float),
            model.x_variables,
            model.u_variables,
            analysis.config.feature_library,
        )
        return float((row @ model.coefficients.T)[0])

    for index in range(1, len(actual)):
        previous = projected[index - 1]
        rate = arrival_rate[index - 1]
        k1 = derivative(previous, rate)
        k2 = derivative(max(0.0, previous + 0.5 * dt * k1), rate)
        k3 = derivative(max(0.0, previous + 0.5 * dt * k2), rate)
        k4 = derivative(max(0.0, previous + dt * k3), rate)
        projected[index] = max(
            0.0,
            previous + dt * (k1 + 2 * k2 + 2 * k3 + k4) / 6.0,
        )

    reflected_train = np.zeros_like(actual)
    reflected_configured = np.zeros_like(actual)
    configured_capacity = 1.0 / 0.055
    for index in range(1, len(actual)):
        net_arrivals = arrival_rate[index - 1]
        reflected_train[index] = max(
            0.0,
            reflected_train[index - 1] + (net_arrivals - service_capacity) * dt,
        )
        reflected_configured[index] = max(
            0.0,
            reflected_configured[index - 1]
            + (net_arrivals - configured_capacity) * dt,
        )

    return {
        "reflected_train_estimated_capacity": reflected_train,
        "reflected_configured_capacity_reference": reflected_configured,
        "sparse_nonnegative_projection": projected,
        "sparse_unconstrained": unconstrained,
        "empty_queue_baseline": np.zeros_like(actual),
    }


def build_forecasts(model, held_out, service_capacity):
    result = {}
    for run_id, data in held_out.items():
        curves = predict_all(model, data, service_capacity)
        actual = data["frame"]["QueueDepth"].to_numpy(dtype=float)
        rates = data["frame"]["ArrivalRate"].to_numpy(dtype=float)
        scores = analysis.evaluate(model, actual, rates, data["sample_times"], service_capacity, data["phases"])
        for key, prediction in curves.items():
            score = scores[key]
            direct_rmse = float(np.sqrt(np.mean((prediction[1:] - actual[1:]) ** 2)))
            direct_mae = float(np.mean(np.abs(prediction[1:] - actual[1:])))
            if not (
                np.isclose(np.max(prediction), score["predicted_peak_queue"], atol=1e-10)
                and np.isclose(direct_rmse, score["rmse"], atol=1e-10)
                and np.isclose(direct_mae, score["mae"], atol=1e-10)
            ):
                raise ValueError(f"Forecast mismatch for {run_id} / {key}")
        result[run_id] = curves
    return result


def plot_trajectories(held_out, forecasts, service_capacity, output_dir):
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 6.0), sharey=True)
    fig.subplots_adjust(top=0.77, bottom=0.19, wspace=0.08)
    line_handles = []

    for axis, profile in zip(axes, PROFILE_ORDER):
        run_ids = [run_id for run_id in analysis.held_out_run_ids if held_out[run_id]["profile"] == profile]
        representative = held_out[run_ids[0]]
        times = representative["sample_times"]

        observed_handle = None
        for run_index, run_id in enumerate(run_ids):
            observed = held_out[run_id]["frame"]["QueueDepth"].to_numpy(dtype=float)
            observed_line, = axis.plot(
                times,
                observed,
                color="#777777",
                linewidth=1.15,
                alpha=0.55,
                label="Observed runs" if run_index == 0 and profile == PROFILE_ORDER[0] else None,
                zorder=2,
            )
            if run_index == 0:
                observed_handle = observed_line
        if profile == PROFILE_ORDER[0]:
            line_handles.append(observed_handle)

        for key, label, color, linestyle in MODEL_SPECS:
            line, = axis.plot(
                times,
                forecasts[run_ids[0]][key],
                color=color,
                linestyle=linestyle,
                linewidth=2.0 if key != "empty_queue_baseline" else 1.5,
                label=label if profile == PROFILE_ORDER[0] else None,
                zorder=3,
            )
            if profile == PROFILE_ORDER[0]:
                line_handles.append(line)

        for phase in representative["phases"][:-1]:
            axis.axvline(phase["end_seconds"], color="0.4", linestyle="--", linewidth=0.8, alpha=0.6)
        axis.set_title(PROFILE_LABELS[profile])
        axis.set_xlabel("Time (s)")
        axis.set_xlim(0, float(times[-1]))
        axis.grid(axis="y", alpha=0.25)
        axis.set_axisbelow(True)

    axes[0].set_ylabel("Waiting queue (jobs)")
    fig.suptitle("Observed and predicted waiting-queue trajectories", fontsize=15, y=0.97)
    fig.legend(
        handles=line_handles,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.91),
        ncol=3,
        frameon=False,
        fontsize=9,
    )
    fig.text(
        0.5,
        0.035,
        "Gray lines show individual held-out runs; model forecasts are deterministic for each profile. "
        "Dashed vertical lines mark scheduled phase changes.",
        ha="center",
        fontsize=9,
    )
    fig.savefig(output_dir / "queue-trajectory-comparison.png", dpi=300, bbox_inches="tight")
    fig.savefig(output_dir / "queue-trajectory-comparison.pdf", bbox_inches="tight")
    plt.close(fig)


def accepted_arrival_counts(run_id):
    run_root = analysis.PROJECT_ROOT / "runs" / run_id
    with (run_root / "app" / "jobs.csv").open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    complete_rows = [row for row in rows if row["accepted_at_utc"] and row["submitted_at"]]
    origin = min(analysis.parse_utc(row["submitted_at"]).timestamp() for row in complete_rows)
    accepted_seconds = np.array(
        [analysis.parse_utc(row["accepted_at_utc"]).timestamp() - origin for row in complete_rows],
        dtype=float,
    )
    edges = np.arange(0.0, 91.0, 1.0)
    counts, _ = np.histogram(accepted_seconds, bins=edges)
    return edges, counts.astype(float)


def plot_arrival_inputs(held_out, output_dir):
    fig, axes = plt.subplots(1, 3, figsize=(16.5, 5.6), sharey=True)
    fig.subplots_adjust(top=0.82, bottom=0.22, wspace=0.08)
    accepted_handle = None
    offered_handle = None

    for axis, profile in zip(axes, PROFILE_ORDER):
        run_ids = [run_id for run_id in analysis.held_out_run_ids if held_out[run_id]["profile"] == profile]
        representative = held_out[run_ids[0]]
        phases = representative["phases"]
        edges = np.arange(0.0, float(representative["sample_times"][-1]) + 1.0, 1.0)
        centers = edges[:-1] + 0.5
        offered = np.array(
            [
                next(
                    (phase["rate_per_second"] for phase in phases
                     if phase["start_seconds"] <= t < phase["end_seconds"]),
                    0.0,
                )
                for t in centers
            ],
            dtype=float,
        )
        schedule = axis.stairs(
            offered,
            edges,
            color="#222222",
            linewidth=1.8,
            label="Offered schedule" if profile == PROFILE_ORDER[0] else None,
            zorder=3,
        )
        if profile == PROFILE_ORDER[0]:
            offered_handle = schedule
        for phase in phases[:-1]:
            axis.axvline(
                phase["end_seconds"], color="0.55", linestyle="--", linewidth=0.8, alpha=0.65, zorder=1
            )
        for index, run_id in enumerate(run_ids):
            run_edges, counts = accepted_arrival_counts(run_id)
            bin_centers = run_edges[:-1] + 0.5
            # A small, fixed per-run horizontal offset exposes coincident
            # observations while remaining much smaller than the one-second bins.
            jitter = np.linspace(-0.18, 0.18, len(run_ids))[index] if len(run_ids) > 1 else 0.0
            points = axis.scatter(
                bin_centers + jitter,
                counts,
                s=15,
                marker="o",
                facecolors="white",
                edgecolors="#0072B2",
                linewidths=0.9,
                alpha=0.85,
                label="Accepted arrivals (each run)" if index == 0 and profile == PROFILE_ORDER[0] else None,
                zorder=5,
            )
            if index == 0 and profile == PROFILE_ORDER[0]:
                accepted_handle = points
        axis.set_title(PROFILE_LABELS[profile])
        axis.set_xlabel("Time (s)")
        axis.set_xlim(0, edges[-1])
        axis.grid(axis="y", alpha=0.25)
        axis.set_axisbelow(True)

    axes[0].set_ylabel("Arrivals per one-second bin (jobs/s)")
    fig.suptitle("Offered schedule and realized accepted arrivals", fontsize=15, y=0.97)
    fig.legend(
        handles=[offered_handle, accepted_handle],
        labels=["Offered schedule", "Accepted arrivals (each run)"],
        loc="lower center",
        bbox_to_anchor=(0.5, 0.09),
        ncol=2,
        frameon=False,
        fontsize=9,
    )
    fig.text(
        0.5,
        0.025,
        "Accepted arrivals are counted in one-second bins; markers are offset slightly by run to reveal overlaps. "
        "The offered schedule is the forecast input; accepted arrivals are shown as a diagnostic.",
        ha="center",
        fontsize=9,
    )
    fig.savefig(output_dir / "offered-vs-accepted-arrivals.png", dpi=300, bbox_inches="tight")
    fig.savefig(output_dir / "offered-vs-accepted-arrivals.pdf", bbox_inches="tight")
    plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=analysis.PROJECT_ROOT / "runs" / "figures",
        help="Directory for PNG previews and vector PDF figures.",
    )
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    held_out = {run_id: analysis.load_run(run_id) for run_id in analysis.held_out_run_ids}
    training = [analysis.load_run(run_id) for run_id in analysis.training_run_ids]
    service_times = [value for run in training for value in run["service_times"]]
    service_capacity = 1.0 / float(np.mean(service_times))
    theta, dx = analysis.make_training_arrays([run["frame"] for run in training])
    optimizer = analysis.build_optimizer(analysis.config.optimizer, analysis.sparsity_threshold)
    optimizer.fit(theta, dx)
    model = SimpleNamespace(
        coefficients=np.asarray(optimizer.coef_),
        x_variables=["QueueDepth"],
        u_variables=["ArrivalRate"],
    )
    forecasts = build_forecasts(model, held_out, service_capacity)

    plot_trajectories(held_out, forecasts, service_capacity, args.output_dir)
    plot_arrival_inputs(held_out, args.output_dir)
    print(args.output_dir / "queue-trajectory-comparison.png")
    print(args.output_dir / "queue-trajectory-comparison.pdf")
    print(args.output_dir / "offered-vs-accepted-arrivals.png")
    print(args.output_dir / "offered-vs-accepted-arrivals.pdf")


if __name__ == "__main__":
    main()
