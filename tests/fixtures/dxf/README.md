# DXF Performance Fixture

File: SchoolProjectEngineersHouse.dxf

Purpose:
Real-world building drawing used for CAD import, parsing,
SnapIndex, GUI responsiveness, and memory regression tests.

SHA-256:
5ad7503093fe15da25a4a61772c50d7db7ff5f1fcb85ad222de16c65ed5ef7b2

Source:
Provided as a project test fixture.

## Performance acceptance suite

Run the end-to-end acceptance suite from the repository root with a headless
Qt platform:

```sh
QT_QPA_PLATFORM=offscreen python tests/benchmarks/cadviewer_performance_acceptance.py \
  --profile ci --timeout 300 --max-gui-gap 2.0 \
  --max-rss-delta-mib 900 --max-live-rss-growth-mib 256
```

The suite generates deterministic small, medium, dense-intersection, and
complex-closed-polyline DXFs; the full profile adds a larger synthetic drawing.
Both profiles also import this real-world fixture through
`CadViewerAdapter.import_dxf_async()`. Each import waits for worker completion
and incremental scene rendering, records peak RSS and event-loop gaps, and
fails on unresolved units, worker leaks, rendering leaks, excessive GUI stall
time, or peak RSS above the configured limit. Repeated imports reuse one
adapter, then dispose it and report current RSS before and after teardown;
their live-RSS growth is separately limited by `--max-live-rss-growth-mib`.
The cancellation case closes the viewer during a deliberately delayed worker
operation and fails if a queued result applies after close was requested.
The suite also closes one adapter and imports with a fresh adapter to verify
that a new document lifecycle can start cleanly.

`--max-rss-delta-mib` defaults to 900 MiB as a portable safety ceiling, not as
a performance target. `--max-live-rss-growth-mib` defaults to 256 MiB and
guards post-teardown growth separately from the process-lifetime peak. CI runs
the acceptance profile twice, so both runs must remain within the same explicit
limits. For the release gate, retain the JSON output as a CI artifact and
repeat the `--profile full` command manually on Fedora with the real 22 MB
engineering drawing; record the host, Python/PySide6 versions, and the
reported RSS and maximum GUI gap.
