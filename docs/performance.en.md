# VoxPlane local viewing performance

[简体中文](performance.md) · [English](performance.en.md) · [Offline report in Chinese](validation/performance-39821751/performance.html) · [Individual imports](validation/performance-39821751/import.csv) · [All groups](validation/performance-39821751/groups.csv)

A 1,000-slice CT folder occupied 525.17 MB and took 0.565 s to open the first 2D frame. The same files in a 299.75 MB ZIP took 0.771 s, including extraction. **File count, slice count and pixel encoding all affect the wait.**

Measured on 17 December 2026 in Shanghai time, on a 10-core Apple M5 Mac with 32 GiB of memory and macOS 27.2.1. We used [VoxPlane development build 39821751](https://github.com/junforge-dev/voxplane/commit/398217512414d852d04e16b53d7d400204788c9b) and Isotome `4047dacb`. The viewing code is the same as in 2.14.0.

We repeated 72 imports on the same Mac with a different display and system load. In the [2.14.0 release check](validation/voxplane-214-release.md), the first 2D image took 0.571 s from a folder and 0.812 s from a ZIP at 1,000 slices. At 3,600 slices it took 1.851 s and 2.776 s, respectively.

## Time from import to a ready image

The app was running with an empty workspace. **Each cell gives median seconds (minimum–maximum) for six independent opens.** Timing began on submission of a file, folder or ZIP. The target view opened as soon as scanning finished. Each column includes scanning and, for ZIP, extraction. The columns are separate trials. MB and GB are decimal.

| Frames | Input | MB | 2D first image | MPR, all 3 planes | 3D volume |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 100 | CT folder | 52.52 | 0.263 (0.258–0.272) | 0.349 (0.337–0.361) | 0.552 (0.533–0.814) |
| 100 | CT ZIP | 29.97 | 0.277 (0.268–0.281) | 0.363 (0.356–0.370) | 0.571 (0.563–0.584) |
| 500 | CT folder | 262.58 | 0.393 (0.389–0.415) | 0.774 (0.679–0.920) | 1.008 (0.992–1.216) |
| 500 | CT ZIP | 149.87 | 0.499 (0.487–0.510) | 0.798 (0.790–0.812) | 1.107 (1.100–1.141) |
| 1,000 | CT folder | 525.17 | 0.565 (0.563–0.665) | 1.195 (1.161–1.599) | 1.570 (1.556–1.970) |
| 1,000 | CT ZIP | 299.75 | 0.771 (0.768–0.788) | 1.376 (1.360–1.394) | 1.787 (1.772–1.818) |
| 2,000 | CT folder | 1,050.33 | 0.902 (0.877–1.075) | 2.381 (2.045–2.889) | 2.724 (2.691–3.549) |
| 2,000 | CT ZIP | 599.50 | 1.332 (1.324–1.381) | 2.508 (2.491–2.549) | 3.146 (3.076–3.202) |
| 3,600 | CT folder | 1,890.60 | 1.479 (1.412–1.641) | 4.055 (3.497–4.964) | 4.671 (4.611–6.059) † |
| 3,600 | CT ZIP | 1,079.10 | 2.268 (2.214–2.316) | 4.348 (4.293–4.470) | 5.990 (5.306–6.070) † |

Each folder contained one synthetic series of 512 × 512, 16-bit CT images at 0.75 mm isotropic spacing, one uncompressed DICOM file per slice. The ZIP used DEFLATE level 6 and contained identical files. The largest case occupied 1.89 GB as a folder or 1.08 GB as a ZIP. Extraction also requires temporary disk space. We tested up to 3,600 slices without establishing a maximum supported size.

† On this Mac, 3D at 3,600 slices used a **512 × 512 × 2,048 preview**. All source slices remained accessible in 2D. The long axis of the coronal and sagittal MPR planes was sampled at up to 1,024 points, preserving the physical span.

### Why we repeated the 3,600-slice MPR case

The initial schedule interleaved different sizes and views. We followed up with 12 consecutive pairs using two fresh processes per pair. Each input went first six times. Both sets of results are shown. [Paired observations](validation/performance-39821751/paired-mpr.csv)

| Input | First 6 | Additional 12 | Scan and extraction in the additional 12 |
| :--- | ---: | ---: | ---: |
| Folder | 4.055 (3.497–4.964) | 3.509 (3.483–3.549) | 1.240 (1.215–1.257) |
| ZIP | 4.348 (4.293–4.470) | 4.350 (4.311–4.426) | 2.069 (2.047–2.150) |

The folder was faster in 12 of the 12 pairs. Subtracting folder time from ZIP time in each pair, the median difference was 0.851 s overall and 0.831 s for the scan. Positive values mean the ZIP took longer. File caching, compression ratio and storage can affect the result.

## Single files, multiple series and public MR

| Frames | Input | MB | 2D first image | MPR, all 3 planes | 3D volume |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 1 | Single CT file | 0.53 | 0.225 (0.218–0.231) | — | — |
| 100 | Enhanced CT file | 52.44 | 0.277 (0.269–0.283) | 0.364 (0.356–0.371) | 0.564 (0.546–0.587) |
| 10 × 100 | 10 CT series · folder | 525.18 | 0.583 (0.573–0.678) | 0.681 (0.651–0.776) | 0.930 (0.880–1.007) |
| 10 × 100 | 10 CT series · ZIP | 299.78 | 0.793 (0.784–0.808) | 0.885 (0.876–0.894) | 1.096 (1.058–1.115) |
| 192 | T1 MR folder | 48.08 | 0.303 (0.294–0.348) | 0.440 (0.404–0.491) | 0.751 (0.733–0.818) |
| 192 | T1 MR ZIP | 13.07 | 0.320 (0.304–0.330) | 0.429 (0.416–0.444) | 0.758 (0.755–0.772) |

- A single CT image has no volume to reconstruct. The enhanced CT file contains 100 frames, which can open directly in MPR or 3D.
- In the 10-series case, we scanned 1,000 files and opened one selected 100-slice series.
- [Thin-3D-T1](mr-test-data.md) contains 192 public T1 MR images at 256 × 256 with 1 mm spacing. The first image was slice 97. Identity display was disabled. All 12,582,912 voxels matched an independent NIfTI reference.

## The same pixels in six lossless encodings

Each folder contained the same 100 CT slices, one per file. We verified equality of all decoded pixels and rotated the order of encodings. Each view was opened six times per encoding. The uncompressed reference was measured again for this comparison. [108 trials](validation/performance-39821751/codecs.csv)

| Lossless encoding | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: |
| Uncompressed | 52.52 | 0.255 (0.239–0.264) | 0.345 (0.336–0.349) | 0.555 (0.524–0.638) |
| RLE | 30.64 | 0.256 (0.244–0.264) | 0.560 (0.555–0.591) | 0.786 (0.778–0.850) |
| JPEG-LS | 23.78 | 0.261 (0.243–0.269) | 0.661 (0.651–0.676) | 0.864 (0.850–0.898) |
| JPEG 2000 | 24.41 | 0.295 (0.286–0.300) | 2.388 (2.380–2.393) | 2.652 (2.644–2.793) |
| HTJ2K (.201) | 25.69 | 0.261 (0.253–0.268) | 0.574 (0.567–0.578) | 0.818 (0.769–0.876) |
| HTJ2K RPCL (.202) | 25.70 | 0.255 (0.244–0.263) | 0.581 (0.578–0.601) | 0.791 (0.770–0.815) |

On these files, compared with lossless JPEG 2000, opening lossless HTJ2K (.201) in MPR took 1.814 s less. Opening it in 3D took 1.834 s less. The reader used complete local frames. Network transfer and progressive display were outside this test.

## Empty window startup

| App copy | First window frame | Separate time to open 100 CT slices in 3D |
| :--- | ---: | ---: |
| First launch | 1.623 (1.601–2.005) | 0.620 (0.591–0.703) |
| Relaunch | 0.895 (0.860–0.906) | 0.519 (0.517–0.550) |

We launched six new APFS copies twice each with empty settings and separate QML caches. Startup runs from the launch request to the first window frame callback. Opening the 100-slice CT folder was timed separately. System caches were retained. We did not simulate a reboot or download quarantine prompts. [12 launches](validation/performance-39821751/launch.csv)

## Memory use on long series

Values are in GiB. We sampled process resident memory about every 10 ms from import through image verification. Each view shows the median peak of six runs. The last column gives the highest sample across all views and repeats for that input. These figures include the application and may miss brief peaks. They do not establish minimum system requirements.

| Slices and input | 2D | MPR | 3D | Highest sample |
| :--- | ---: | ---: | ---: | ---: |
| 100 CT folder | 0.44 | 0.57 | 0.63 | 0.64 |
| 100 CT ZIP | 0.46 | 0.59 | 0.62 | 0.65 |
| 500 CT folder | 0.45 | 0.97 | 1.40 | 1.43 |
| 500 CT ZIP | 0.47 | 0.97 | 1.40 | 1.43 |
| 1,000 CT folder | 0.47 | 1.48 | 2.40 | 2.41 |
| 1,000 CT ZIP | 0.46 | 1.49 | 2.39 | 2.41 |
| 2,000 CT folder | 0.47 | 2.46 | 4.33 | 4.36 |
| 2,000 CT ZIP | 0.47 | 2.47 | 4.37 | 4.37 |
| 3,600 CT folder | 0.48 | 4.03 | 7.97 | 7.98 |
| 3,600 CT ZIP | 0.49 | 4.04 | 7.39 | 7.98 |
| 192 T1 MR folder | 0.42 | 0.48 | 0.52 | 0.54 |
| 192 T1 MR ZIP | 0.44 | 0.50 | 0.52 | 0.52 |

## Interaction during the first 3D render

We compared source builds before and after moving 3D range calculation to a background thread. Each build had one 100-slice warm-up. We alternated the builds and recorded the longest interval between UI timer callbacks during each 3D open. These are medians across six pairs. For total opening time, use the package results above. [Source comparison](validation/performance-39821751/responsiveness.csv)

| Slices | 2422ef1c | 39821751 |
| :--- | ---: | ---: |
| 100 | 140 ms | 129 ms |
| 1,000 | 424 ms | 296 ms |
| 3,600 | 675 ms | 401 ms |

All 19 pairs, including the warm-up, had matching pixel digests. The medians exclude the warm-up.

## What takes time before the first 2D image

We timed the source build separately to distinguish ZIP handling from pixel decoding. Each cell gives the median in **milliseconds** over six runs. The scan includes member checks, decompression and writes. The first image load includes DICOM reading, pixel decoding, intensity conversion and preparation of the display image. It ends before the window is painted. The columns overlap. [36 trials](validation/performance-39821751/stages.csv)

| Slices | Input | Scan | Of which ZIP extraction | First image load | Of which pixel decode |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 91.60 | — | 2.43 | 0.20 |
| 100 | ZIP | 112.03 | 39.65 | 2.55 | 0.20 |
| 1,000 | Folder | 399.04 | — | 2.45 | 0.20 |
| 1,000 | ZIP | 613.65 | 230.41 | 2.41 | 0.20 |
| 3,600 | Folder | 1,252.17 | — | 2.59 | 0.21 |
| 3,600 | ZIP | 2,114.26 | 822.12 | 2.59 | 0.20 |

## Adding views of an open CT series

Keep the 2D tab open and create another view of the same CT. The first two columns of times start from 2D. In the last two, the other volume view is also open, so VoxPlane can reuse the decoded volume. Each time is a median in seconds over six runs of the source build. Scanning and ZIP extraction have already finished. These timings cover creating another view. Selecting a tab that already exists is a different action. [240 steps](validation/performance-39821751/switches.csv)

| Slices | Source | 2D → MPR | 2D → 3D | MPR after 3D | 3D after MPR |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 0.186 | 0.463 | 0.207 | 0.377 |
| 100 | ZIP | 0.183 | 0.433 | 0.205 | 0.390 |
| 500 | Folder | 0.432 | 0.754 | 0.219 | 0.469 |
| 500 | ZIP | 0.425 | 0.758 | 0.217 | 0.466 |
| 1,000 | Folder | 0.742 | 1.151 | 0.242 | 0.598 |
| 1,000 | ZIP | 0.737 | 1.165 | 0.239 | 0.594 |
| 2,000 | Folder | 1.337 | 1.987 | 0.256 | 0.840 |
| 2,000 | ZIP | 1.330 | 1.965 | 0.253 | 0.836 |
| 3,600 | Folder | 2.692 | 3.700 | 0.253 | 1.329 |
| 3,600 | ZIP | 2.250 | 3.374 | 0.259 | 1.400 |

With all three tabs open on a 1,000-slice CT folder, switching from 2D back to MPR took **101.66 ms**. Returning from 2D to 3D took **65.13 ms**. We measured six clicks in each direction, starting from the button press in the application. The [offline page](validation/performance-39821751/performance.html) includes 180 tab selections covering all five sizes.

## First window and level adjustment in 3D

We alternated source builds `779e3ce7` and `39821751` on the same Mac. Each cell is a median in **milliseconds** across six pairs. Handler time measures how long the UI thread took to handle the first drag movement. Ready time starts at the same event and includes processing until the updated image can be exported.

| Slices | Handler before | Handler after | Ready before | Ready after |
| :--- | ---: | ---: | ---: | ---: |
| 100 | 5.42 | 0.39 | 43.66 | 43.98 |
| 1,000 | 36.17 | 0.54 | 98.06 | 56.89 |
| 3,600 | 121.85 | 0.35 | 167.50 | 42.13 |

With the original CT buffer, VoxPlane reuses the intensity range calculated during texture preparation. A resampled texture cannot supply this range. All 108 pairs of windowing or rotation actions matched in window values, rotation and pixel digests. [216 actions](validation/performance-39821751/gesture.csv)

## Scrolling, analysis and workspace cleanup

Times are in **milliseconds**. We timed water phantom analysis on a copy of the packaged app from tool selection to the result frame. Other rows use the same source revision. Scrolling measures the time from the last event in a burst to the target slice frame. We checked the slice and its pixels for 10 bursts with 2,360 wheel events in total.

| Operation | Runs | Median | Minimum | Maximum |
| :--- | ---: | ---: | ---: | ---: |
| Water QA on first launch | 6 | 244.6 | 242.9 | 265.4 |
| Water QA on relaunch | 6 | 211.4 | 208.2 | 214.1 |
| Frame after a wheel burst | 10 | 21.5 | 10.2 | 31.2 |
| New workspace ready | 12 | 26.2 | 21.9 | 88.8 |
| ZIP directory removed | 6 | 304.8 | 264.8 | 501.1 |

After 12 rounds alternating folders and ZIPs, build `bf61adcf` retained 5.88 GB of extracted files. The new version had **0 bytes** left five seconds after each reset. In a separate run with autosave in progress, it removed the ZIP data in 0.829 s. Workspace readiness and cleanup share a start time. These checks cover ordinary in-app resets and closures. The original files stayed in place.

[Water QA](validation/performance-39821751/water.csv) · [Scrolling](validation/performance-39821751/scroll.csv) · [Workspace cleanup](validation/performance-39821751/workspace.csv)


## Memory remaining after clearing a series

We started each source build four times, alternating which build ran first. Each process opened a CT series in 2D, MPR and 3D, then cleared the workspace. The eight cycles alternated folders and ZIPs. We opened 1,000 slices twice, 3,600 slices four times, then 1,000 slices twice. [All 64 cycles](validation/performance-39821751/memory.csv)

| Cycle and input | f2990e90 (MB) | 39821751 (MB) |
| :--- | ---: | ---: |
| 1 · 1,000 slices, folder | 709.90 | 583.03 |
| 3 · 3,600 slices, folder | 4,074.98 | 724.63 |
| 6 · 3,600 slices, ZIP | 3,805.79 | 801.58 |
| 8 · 1,000 slices, ZIP | 853.22 | 810.58 |

These are median macOS process footprints (`phys_footprint`) across four runs, five seconds after clearing the workspace. They include the empty window and runtime. The test did not force garbage collection or ask the system to release memory before sampling. The earlier peak resident memory table uses a different measure. Do not subtract one from the other.

After the last cycle, we waited about 10 more seconds before sampling again. Median footprints were **681.99 MB** for the previous build and **792.70 MB** for this candidate. This sample also preceded manual garbage collection. See `final_idle_footprint` in the same CSV. The five-second measurements describe short-term recovery. They cannot establish long-term memory use.

## Method and scope

- We used an isolated timing copy from the local installer, verifying the Python module archive, native code section and 1,694 other files and links. The copy adds a background timing entry point and an ad hoc signature. The Mac was connected to power, with Low Power Mode off and the file cache retained. The screen was locked. Rendering used Cocoa, Metal and native VTK. The window was 1,440 × 900 at 2× Retina scale, with a 1,556 × 1,596 pixel 3D viewport.
- For 2D and MPR, we waited for the required views, timed the next Qt frame callback, then checked the window image. MPR required all three planes. For 3D, we timed export readiness, then read the rendered front buffer without re-rendering. These measurements end inside the app and exclude panel latency.
- The groups contain 276 independent imports, 24 additional large-series opens, 108 encoding trials and 12 launches. Each run checked process exit and temporary image, archive and lock cleanup. The timings do not cover Windows desktops, mobile devices, network access or other hardware.
- One exit check failed in an earlier encoding block. The process was gone on recheck. We excluded that entire block, checked launcher status and process termination separately, and repeated six warm-ups and all 108 timed opens.
- Download the [offline report in Chinese](validation/performance-39821751/performance.html) and open it locally to change slice count, inspect variation, save individual CSVs, download all 14 tables in one ZIP or print a three-page summary. It requires no connection.
- [Archived measurements](https://github.com/junforge-dev/voxplane/blob/8b4b3cec82ac49ecefe07641524fce0ecaa1cc1b/docs/performance.en.md) used a different method for external window observation.

## Repeat the source measurements

Run from the repository root in a desktop session with native OpenGL. Choose new output paths. Start with fewer slices if memory or temporary disk space is tight. The tests use the primary display if the named screen is unavailable. These commands time source imports and view changes. Observing the Mac app window requires separate instrumentation. The commands below use macOS shell syntax. Replace `T27qs-20` with the name of the desired screen if needed. In Windows PowerShell, start each command at `uv` to use the primary display.

**Start with 100 slices.** The command generates synthetic CT data for a folder and a ZIP. It runs each of five viewing sequences twice per input, starting 20 viewer processes in total. Leave the test windows visible and let the script control them. The terminal lists input sizes, times to the first image and individual view changes. Compare rows with the same viewing sequence.

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_study.py build/ct-quick.json --slices 100 --repeats 2 --routes 2d-mpr-3d 2d-3d-mpr 2d mpr 3d
```

**Full measurements.** The first command below starts 300 viewer processes. To test fewer sizes, keep only the counts closest to your typical studies after `--slices`.

```sh
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_study.py build/ct-views.json --slices 100 500 1000 2000 3600 --routes 2d-mpr-3d 2d-3d-mpr 2d mpr 3d --repeats 6
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_individual.py build/ct-single.json --repeats 6
```

For the codec comparison, install the sample encoder in a separate directory. Timed viewer processes still use the locked application dependencies.

```sh
uv pip install --no-deps --target build/encoder imagecodecs==2026.10.10
VOXPLANE_TEST_SCREEN=T27qs-20 uv run --locked --group dev python tests/manual/benchmark_lossless.py build/ct-lossless.json --encoder-dir build/encoder --slices 100 --repeats 6
```
