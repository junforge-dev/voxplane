# VoxPlane local viewing performance

[简体中文](performance.md) · [English](performance.en.md) · [macOS imports (CSV)](validation/macos-import-20261216.csv) · [Source trials (CSV)](validation/performance-20261216.csv)

Measured on 16 December 2026 with VoxPlane development commit `593ae712` and Isotome `557b6b88`. These measurements describe an Apple M5 Mac with 32 GiB of memory. They do not establish a maximum study size or predict performance on other machines.

## macOS test build · From import to a visible image

Each figure gives the **median seconds (minimum–maximum)** for six fresh sessions. The app was already open with an empty workspace. Each column starts with the request to import a folder or ZIP. The reader opens the requested view as soon as scanning finishes. ZIP times include extraction.

| Slices | Source | MB | 2D first image | MPR, all 3 planes | 3D volume |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.271 (0.259–0.276) | 0.372 (0.361–0.389) | 0.581 (0.538–0.630) |
| 100 | ZIP | 30.0 | 0.293 (0.288–0.317) | 0.383 (0.378–0.412) | 0.573 (0.555–0.636) |
| 500 | Folder | 262.6 | 0.422 (0.394–0.513) | 0.778 (0.714–0.904) | 1.100 (1.061–1.227) |
| 500 | ZIP | 149.9 | 0.543 (0.521–0.566) | 0.926 (0.879–0.932) | 1.251 (1.216–1.404) |
| 1,000 | Folder | 525.2 | 0.568 (0.552–0.652) | 1.266 (1.226–1.522) | 1.722 (1.708–1.880) |
| 1,000 | ZIP | 299.7 | 0.865 (0.819–0.946) | 1.499 (1.461–1.588) | 2.013 (1.993–2.036) |
| 2,000 | Folder | 1,050.3 | 0.945 (0.885–1.095) | 2.344 (2.123–2.805) | 3.462 (3.007–3.984) |
| 2,000 | ZIP | 599.5 | 1.425 (1.409–1.593) | 2.707 (2.691–2.794) | 3.774 (3.566–4.436) |

Use the source size to compare wait times. For example, the folder and ZIP in each pair contained exactly the same images. Each test used a warm system file cache. The timings exclude app launch, file selection and human interaction. They include the time to observe the image in the captured window.

We ran 144 imports using a local copy of the app from the disk image. A test launcher opened the selected view and kept the window in the background without accepting pointer input. We enabled `LSBackgroundOnly`, renewed the local signature and verified the frozen Python module archive, native code section and 1,694 other files and links. The copy was not notarized. We measured only the test window, at up to 60 Hz. Timing ended on the first match with an independent reference, including all three planes for MPR. We also verified the loaded slice, grid or volume, checked 15,781 sampled frames from the first match onwards and compared four additional screenshots per run. The same pixel tolerances are used below for recovery.

**First use of 3D.** The system had already loaded the 3D libraries before these runs. In a separate observation in a fresh development environment, switching a 100-slice series from 2D to 3D took 27.77 s. This run included one second of stack sampling. In a separate first run of the packaged test copy, restoring a saved 100-slice folder in 3D took 1.29 s from pressing Resume. The two tests follow different paths and start at different points. The longest interval between 10 ms UI timer ticks was 6.44 s in the development run. In the source benchmark with warm caches, the largest interval during a 2,000-slice 3D view was 1.499 s. Timer gaps indicate possible pauses and do not measure input latency directly.

**App launch.** Launching the macOS background test copy took 0.87 s to the first Qt render across 7 runs (median, range 0.84–2.11 s). The first trial took 2.11 s and is included. Each run used a fresh profile. To avoid taking focus we enabled `LSUIElement` and renewed the ad-hoc signature on a copy. We checked the executable code and bundled resources against the app copied from the disk image. The app already resided on disk. Installation, operating system download checks, the update health delay and image loading are excluded.

## macOS test build · Single files and a study with 10 series

| Input | DICOM files | Frames viewed | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Standard CT | 1 | 1 | 0.53 | 0.229 (0.207–0.240) | — | — |
| RLE lossless CT | 1 | 1 | 0.29 | 0.237 (0.222–0.255) | — | — |
| Enhanced CT | 1 | 100 | 52.44 | 0.308 (0.277–0.375) | 0.385 (0.379–0.404) | 0.581 (0.553–0.691) |
| 10 series, folder | 1,000 | 100 | 525.18 | 0.601 (0.574–0.655) | 0.693 (0.676–0.756) | 0.928 (0.888–0.960) |
| 10 series, ZIP | 1,000 | 100 | 299.78 | 0.901 (0.841–0.929) | 0.993 (0.963–1.029) | 1.226 (1.148–1.278) |

Times are median seconds (minimum–maximum) for six imports per cell. The first three rows each start with a single DICOM file. A single-frame CT has no stack for a volume view. The other two inputs contain ten series of 100 slices each, using identical pixels across series to hold rendering work constant. The app scans all 1,000 files, then opens the first series. Only 100 slices go into the volume. Both file count and the size of the selected series matter when comparing load times. [All 66 measurements (CSV)](validation/macos-examples-20261216.csv)

## Source build · Opening a single .dcm file

Each row passes a file path directly to the app. One Enhanced CT file contains 100 frames. Each result is the median of 6 runs in seconds, with the range in parentheses.

| Input | Frames | MB | 2D first image |
| :--- | ---: | ---: | ---: |
| Uncompressed CT | 1 | 0.53 | 0.237 (0.218–0.256) |
| RLE lossless CT | 1 | 0.29 | 0.240 (0.204–0.254) |
| Enhanced CT | 100 | 52.44 | 0.288 (0.284–0.304) |

## How the DICOM transfer syntax affects load time

These are **median seconds** for six imports per cell in the source environment. Each folder holds the same 100 slices in 100 files. We compared all 26,214,400 stored pixels with the uncompressed input before timing. The only change to the image data was the lossless encoding. No outer ZIP was used. [Measurements by transfer syntax (CSV)](validation/lossless-20261216.csv)

| Lossless input | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: |
| Uncompressed | 52.5 | 0.271 | 0.355 | 0.540 |
| RLE | 30.6 | 0.266 | 0.578 | 0.793 |
| JPEG-LS | 23.8 | 0.262 | 0.683 | 0.900 |
| JPEG 2000 | 24.4 | 0.307 | 2.494 | 2.743 |
| HTJ2K | 25.7 | 0.267 | 0.601 | 0.838 |
| HTJ2K RPCL | 25.7 | 0.266 | 0.602 | 0.914 |

Both HTJ2K tests read complete local frames. They used lossless transfer syntaxes ending in `.201` and `.202` (RPCL). These results do not measure progressive network loading.

## Source build · Time to switch views

Median seconds from the view command to the new image. Each route has 6 runs. The two left-hand timing columns start with a 2D view and build a volume. The two right-hand columns measure the final switch in a three-view session. The script verified that MPR and 3D reused the same volume object. The timings for each step are independent. Do not add them to the end-to-end timings.

| Slices | Source | MB | 2D → MPR | 2D → 3D | MPR → 3D | 3D → MPR |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.192 | 0.456 | 0.408 | 0.229 |
| 100 | ZIP | 30.0 | 0.189 | 0.434 | 0.375 | 0.216 |
| 500 | Folder | 262.6 | 0.475 | 0.860 | 0.551 | 0.228 |
| 500 | ZIP | 149.9 | 0.462 | 0.916 | 0.558 | 0.224 |
| 1,000 | Folder | 525.2 | 0.812 | 1.379 | 0.738 | 0.250 |
| 1,000 | ZIP | 299.7 | 0.795 | 1.391 | 0.732 | 0.251 |
| 2,000 | Folder | 1,050.3 | 1.443 | 2.461 | 1.151 | 0.263 |
| 2,000 | ZIP | 599.5 | 1.485 | 2.531 | 1.198 | 0.284 |

<details>
<summary>Source build timings from import, including list and scan times</summary>

This second measurement uses a development environment with the same application code and locked dependencies. The timer stops at the Qt frame swap for 2D and MPR, or when the native 3D viewport is ready for export. Each cell lists median seconds and range for 12 first 2D images, 6 MPR views or 6 3D views.

| Slices | Source | MB | 2D first image | MPR, all 3 planes | 3D volume |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.277 (0.261–0.296) | 0.371 (0.344–0.387) | 0.547 (0.519–0.765) |
| 100 | ZIP | 30.0 | 0.285 (0.272–0.312) | 0.384 (0.379–0.391) | 0.568 (0.546–0.785) |
| 500 | Folder | 262.6 | 0.399 (0.388–0.468) | 0.769 (0.736–0.809) | 1.189 (1.081–1.233) |
| 500 | ZIP | 149.9 | 0.511 (0.494–0.526) | 0.855 (0.847–0.918) | 1.259 (1.240–1.332) |
| 1,000 | Folder | 525.2 | 0.585 (0.567–0.737) | 1.264 (1.254–1.399) | 1.804 (1.753–1.913) |
| 1,000 | ZIP | 299.7 | 0.830 (0.803–0.954) | 1.593 (1.547–1.890) | 2.095 (2.010–2.209) |
| 2,000 | Folder | 1,050.3 | 0.953 (0.929–1.188) | 2.400 (2.245–2.628) | 3.941 (3.285–4.569) |
| 2,000 | ZIP | 599.5 | 1.509 (1.415–1.746) | 3.251 (3.011–3.761) | 4.587 (4.022–5.146) |

Median seconds from import across all 24 runs per source and size. The first event is when the series list receives an entry. The second is when the full scan finishes. Both are included in end-to-end timings.

| Slices | Source | MB | First list entry | Scan complete |
| ---: | :--- | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.072 | 0.103 |
| 100 | ZIP | 30.0 | 0.099 | 0.123 |
| 500 | Folder | 262.6 | 0.215 | 0.236 |
| 500 | ZIP | 149.9 | 0.328 | 0.351 |
| 1,000 | Folder | 525.2 | 0.393 | 0.415 |
| 1,000 | ZIP | 299.7 | 0.653 | 0.680 |
| 2,000 | Folder | 1,050.3 | 0.761 | 0.789 |
| 2,000 | ZIP | 599.5 | 1.371 | 1.419 |

</details>

## Resuming a workspace in the macOS test build

[Restore measurements (CSV)](validation/recovery-20261216.csv) · Six fresh processes per cell. Values are median seconds (minimum–maximum).

| Slices | Source | MB | 2D | MPR | 3D |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.558 (0.277–0.798) | 0.856 (0.348–0.866) | 1.123 (0.609–1.271) |
| 100 | ZIP | 30.0 | 0.793 (0.297–0.830) | 0.646 (0.380–0.869) | 0.722 (0.616–1.345) |
| 1,000 | Folder | 525.2 | 0.912 (0.742–0.996) | 1.617 (1.444–1.700) | 2.086 (1.959–2.444) |
| 1,000 | ZIP | 299.7 | 1.046 (0.976–1.085) | 1.806 (1.696–2.250) | 2.322 (2.125–2.685) |

The recovery test used a separate background copy with the `LSBackgroundOnly` flag and a renewed ad-hoc signature. A test launcher blocked focus and pointer input. We verified that the frozen Python module archive, the native code section and all 1,694 other files and links matched the installed app. Each saved workspace referenced one series and one open view. Timing starts when the recovery button is pressed and ends when the image appears in a window capture. It includes rereading sources, restoring the session and observing the screen. App launch and the recovery prompt are excluded. This test measures a separate workflow from importing into an empty workspace.

The capture stream watched only the test window at up to 60 Hz. Each region had to match at least 94% of its selected image samples within 24 levels per RGB channel. MPR required all three planes. We checked every sampled frame for about 1.8 s after the first match, three still captures during that interval, a final still, the view name and the frame count. Capture and automation add overhead.

## Test conditions

- The data are synthetic 512 × 512, 16-bit CT images at 0.75 mm spacing, one series per study except in the 10-series test. Paired folders contain one uncompressed DICOM file per slice. ZIP uses DEFLATE level 6. The harness checked every extracted byte against the folder. File sizes are decimal MB.
- The computer has a 10-core Apple M5, local storage and macOS 27.2.1. The source environment used Python 3.13.14, Qt 6.11.3 with Metal, and VTK 9.5.2 with OpenGL GPU volume rendering. Window size was 1440 × 900 at 1×. Performance on Windows, remote archives, mixed studies from different scanners and other transfer syntaxes require separate measurements.
- The source benchmark for each route used a new process, empty workspace and disposable settings. The system file cache stayed enabled. The harness waited 400 ms after the initial window frame before submitting a local import. Two batches measured routes starting with 2D and routes opening MPR or 3D directly. Input order alternated for each route. File selection and user delays are excluded.
- For 2D and MPR the clock stopped on a Qt frame swap after the data were ready. For 3D it stopped when the native viewport was ready for export. The harness checked displayed pixels and slice numbers, all three MPR planes, or the existing VTK front buffer without requesting another render. Screenshots and checks were outside the timed interval.
- For 2,000 slices the sagittal and coronal display grids were 512 × 1,024 with a row spacing near 1.466 mm. They covered the full 1,499.25 mm from first to last sample. The source volume retained 2,000 slices.
- With 2,000 slices and all three views open in order 2D → MPR → 3D, the median sampled peak resident memory was 5.28 GB for folders and 5.29 GB for ZIP. Sampling at roughly 50 ms includes verification and may miss short peaks. This cannot determine minimum RAM or GPU memory.

## Reproduce the measurement

Run from the repository root with a desktop session, native OpenGL and new output paths. The folder, ZIP and single-file benchmarks use the same commit as the app. The additional transfer syntax driver is included with this report. A local wrapper recorded placement on the secondary display and blocked focus and pointer input. These commands measure source imports and view changes. The macOS package tests use a separate window observer.

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_study.py build/paired.json --slices 100 500 1000 2000 --repeats 6 --routes 2d-mpr-3d 2d-3d-mpr
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_study.py build/direct.json --slices 100 500 1000 2000 --repeats 6 --routes mpr 3d
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_individual.py build/single.json --repeats 6
```

To reproduce the optional six-encoding comparison, use Python 3.13 and an available build of the external encoder. The first command installs the fixture generator into a separate directory. The reader process uses the locked application environment.

```sh
uv pip install --no-deps --target build/encoder imagecodecs==2026.10.10
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_lossless.py build/lossless.json --encoder-dir build/encoder --slices 100 --repeats 6
```

The JSON files include per-run values and summaries. In the macOS CSV, `visible_ms` records the external observation and `data_ready_ms` is the in-app status. They use separate clocks, so do not subtract the two columns. The adjacent frame directories contain the checked images. In the CSV, `from_drop_ms` belongs only to the first view in each process. `view_ms` starts at the command to open that view. The process memory peak is repeated on every row for that process.
