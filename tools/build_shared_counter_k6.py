"""Build the pinned Windows k6 with a QPC scenario-start capture overlay.

The source checkout is read only. Go's overlay facility applies changes in a
temporary directory. The output binary and its manifest must not already exist.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile

K6_COMMIT = "00a9a1b7f552d6bb4337278b10ae25aac0f4e666"
GO_VERSION = "go1.25.12"


def validate_binary(binary):
    binary = Path(binary)
    manifest = json.loads(binary.with_suffix(binary.suffix + ".manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1 or manifest.get("k6_commit") != K6_COMMIT:
        raise ValueError("shared-counter k6 manifest does not identify the pinned source")
    if hashlib.sha256(binary.read_bytes()).hexdigest() != manifest.get("binary_sha256"):
        raise ValueError("shared-counter k6 checksum mismatch")
    return manifest


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected exactly one source match for {old[:80]!r}")
    return text.replace(old, new, 1)


def patched_sources(source):
    def read(name):
        return (source / name).read_text(encoding="utf-8")

    state = replace_once(read("lib/executors.go"),
        "StartTime      time.Time\n\tProgressFn", 
        "StartTime      time.Time\n\tSharedCounterBefore, SharedCounterAfter, SharedCounterFrequency int64\n\tProgressFn")
    helper = replace_once(read("lib/executor/helpers.go"),
        "\tstartTime = time.Now()\n\tmaxEndTime := startTime.Add(regularDuration + gracefulStop)",
        "\treturn getDurationContextsAt(parentCtx, regularDuration, gracefulStop, time.Now())\n}\n\n"
        "func getDurationContextsAt(parentCtx context.Context, regularDuration, gracefulStop time.Duration, startTime time.Time) (\n"
        "\tmaxDurationCtx, regDurationCtx context.Context, maxDurationCancel func(), regDurationCancel func(),\n) {\n"
        "\tmaxEndTime := startTime.Add(regularDuration + gracefulStop)")
    helper = replace_once(helper,
        "return startTime, maxDurationCtx, maxDurationCtx, maxDurationCancel, maxDurationCancel",
        "return maxDurationCtx, maxDurationCtx, maxDurationCancel, maxDurationCancel")
    helper = replace_once(helper,
        "return startTime, maxDurationCtx, regDurationCtx, maxDurationCancel, regDurationCancel",
        "return maxDurationCtx, regDurationCtx, maxDurationCancel, regDurationCancel")
    helper = replace_once(helper,
        "\treturn getDurationContextsAt(parentCtx, regularDuration, gracefulStop, time.Now())",
        "\tstartTime = time.Now()\n\tmaxDurationCtx, regDurationCtx, maxDurationCancel, regDurationCancel = getDurationContextsAt(parentCtx, regularDuration, gracefulStop, startTime)\n\treturn")
    executor = read("lib/executor/constant_arrival_rate.go")
    executor = replace_once(executor, '\t"math/big"', '\t"math/big"\n\t"os"\n\t"syscall"\n\t"unsafe"')
    executor = replace_once(executor,
        "\tstartTime, maxDurationCtx, regDurationCtx, cancel, regCancel := getDurationContexts(parentCtx, duration, gracefulStop)",
        "\tvar counterBefore, counterAfter, counterFrequency int64\n"
        '\tif os.Getenv("SDMODELER_SHARED_COUNTER") == "1" {\n'
        "\t\tcounterFrequency = sharedQPCValue(sharedQPCFrequency)\n"
        "\t\tif counterFrequency > 0 { counterBefore = sharedQPCValue(sharedQPCCounter) }\n\t}\n"
        "\tstartTime := time.Now()\n"
        "\tif counterFrequency > 0 { counterAfter = sharedQPCValue(sharedQPCCounter) }\n"
        "\tmaxDurationCtx, regDurationCtx, cancel, regCancel := getDurationContextsAt(parentCtx, duration, gracefulStop, startTime)")
    executor = replace_once(executor, "\t\tStartTime:  startTime,",
        "\t\tStartTime: startTime,\n\t\tSharedCounterBefore: counterBefore, SharedCounterAfter: counterAfter, SharedCounterFrequency: counterFrequency,")
    executor += '''\n// Windows-only QPC capture for the pinned shared-counter build.\nvar sharedQPCDLL = syscall.NewLazyDLL("kernel32.dll")\nvar sharedQPCCounter = sharedQPCDLL.NewProc("QueryPerformanceCounter")\nvar sharedQPCFrequency = sharedQPCDLL.NewProc("QueryPerformanceFrequency")\nfunc sharedQPCValue(proc *syscall.LazyProc) int64 {\n    var value int64\n    result, _, _ := proc.Call(uintptr(unsafe.Pointer(&value)))\n    if result == 0 { return 0 }\n    return value\n}\n'''
    execution = replace_once(read("internal/js/modules/k6/execution/execution.go"),
                             '\t"fmt"', '\t"fmt"\n\t"strconv"')
    execution = replace_once(execution, '\t\t"progress": func() any {',
        '''\t\t"sharedCounterStart": func() any {
            ss := getScenarioState()
            if ss.SharedCounterFrequency <= 0 || ss.SharedCounterBefore <= 0 || ss.SharedCounterAfter < ss.SharedCounterBefore { return nil }
            return map[string]string{
                "before": strconv.FormatInt(ss.SharedCounterBefore, 10),
                "after": strconv.FormatInt(ss.SharedCounterAfter, 10),
                "frequency": strconv.FormatInt(ss.SharedCounterFrequency, 10),
            }
        },
\t\t"progress": func() any {''')
    return {"lib/executors.go": state, "lib/executor/helpers.go": helper,
            "lib/executor/constant_arrival_rate.go": executor,
            "internal/js/modules/k6/execution/execution.go": execution}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--go", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if os.name != "nt":
        parser.error("the shared-counter build requires Windows")
    source, go, output = args.source.resolve(), args.go.resolve(), args.output.resolve()
    manifest = output.with_suffix(output.suffix + ".manifest.json")
    if output.exists() or manifest.exists():
        parser.error("output and manifest must be new files")
    def git(*arguments):
        return subprocess.check_output(["git", "-C", str(source), *arguments], text=True).strip()
    if git("rev-parse", "HEAD") != K6_COMMIT or git("status", "--porcelain"):
        parser.error("source must be a clean checkout of the pinned k6 commit")
    version = subprocess.check_output([str(go), "version"], text=True).strip()
    if GO_VERSION not in version:
        parser.error(f"expected {GO_VERSION}, got {version}")
    overlays = patched_sources(source)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="sdmodeler-k6-overlay-") as temporary:
        temporary = Path(temporary)
        replacements = {}
        for index, (name, content) in enumerate(overlays.items()):
            path = temporary / f"{index}.go"
            path.write_text(content, encoding="utf-8")
            replacements[str(source / name)] = str(path)
        overlay = temporary / "overlay.json"
        overlay.write_text(json.dumps({"Replace": replacements}), encoding="utf-8")
        environment = os.environ.copy()
        environment["GOTOOLCHAIN"] = "local"
        subprocess.run([str(go), "build", "-overlay", str(overlay), "-o", str(output), "."],
                       cwd=source, env=environment, check=True)
    evidence = {"schema_version": 1, "k6_commit": K6_COMMIT, "go_version": version,
                "overlay_sha256": {name: hashlib.sha256(content.encode()).hexdigest()
                                   for name, content in overlays.items()},
                "binary_sha256": hashlib.sha256(output.read_bytes()).hexdigest()}
    with manifest.open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, sort_keys=True)
        stream.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
