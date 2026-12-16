# VoxPlane local viewing performance

[简体中文](performance.md) · [English](performance.en.md) · [Mac imports CSV](validation/performance-2422ef1c/macos-import.csv) · [Source measurements CSV](validation/performance-2422ef1c/performance.csv)

Measured on 16 December 2026 (UTC) on a Mac with a 10-core Apple M5, 32 GiB of memory and macOS 27.2.1. We tested VoxPlane development commit `2422ef1c` with Isotome `557b6b88`. The public 2.13.0 release predates this build. These results describe one machine, synthetic CT studies and a public MR sample. The largest sample had 3,600 slices. We did not test the application's maximum capacity.

## From folder or ZIP import to a visible image

The app was running with an empty workspace. At the start of the test, the Mac was connected to AC power with Low Power Mode off. We kept the existing system file cache. Available memory can affect cache hits. Each cell gives **median seconds (minimum–maximum)** across six fresh processes. We started each timer at import and opened the target view automatically when scanning finished. Every column includes import and, for ZIP, extraction. All three MPR planes had to be visible together.

| Slices | Source | MB | 2D first image | MPR, all 3 planes | 3D volume |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.279 (0.271–0.325) | 0.376 (0.360–0.395) | 0.629 (0.549–0.866) |
| 100 | ZIP | 30.0 | 0.295 (0.292–0.319) | 0.397 (0.395–0.422) | 0.634 (0.622–0.708) |
| 500 | Folder | 262.6 | 0.413 (0.411–0.447) | 0.729 (0.712–0.943) | 1.102 (1.087–1.139) |
| 500 | ZIP | 149.9 | 0.538 (0.524–0.554) | 0.860 (0.829–0.880) | 1.218 (1.202–1.228) |
| 1,000 | Folder | 525.2 | 0.588 (0.573–0.678) | 1.282 (1.228–1.555) | 1.754 (1.703–1.800) |
| 1,000 | ZIP | 299.7 | 0.810 (0.797–0.814) | 1.501 (1.476–1.530) | 1.962 (1.944–2.039) |
| 2,000 | Folder | 1,050.3 | 0.936 (0.898–1.109) | 2.323 (2.138–2.847) | 3.285 (3.041–3.541) |
| 2,000 | ZIP | 599.5 | 1.395 (1.387–1.449) | 2.687 (2.607–2.771) | 3.529 (3.502–3.560) |
| 3,600 | Folder | 1,890.6 | 1.581 (1.401–1.770) | 4.153 (3.577–5.068) | 6.284 (4.962–6.507) † |
| 3,600 | ZIP | 1,079.1 | 2.331 (2.265–2.394) | 4.479 (4.444–4.529) | 6.531 (6.274–7.093) † |

**† 3D preview**　This GPU supports a maximum 3D texture dimension of 2,048. At 3,600 slices the app identified the 512 × 512 × 2,048 preview on screen. All 3,600 source slices remained available in 2D. Consider the rendering resolution when comparing times.

Each ZIP contained the exact same DICOM bytes as the corresponding folder. Each uncompressed file held one 512 × 512, 16-bit slice, with 0.75 mm spacing on all axes. ZIPs used DEFLATE level 6. MB and GB are decimal. The largest ZIP was about 1.08 GB and expanded to 1.89 GB. Allow extra temporary disk space for extraction.

## A single DICOM file and a study with multiple series

| Input | DICOM files | Frames viewed | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| Standard CT | 1 | 1 | 0.53 | 0.238 (0.223–0.242) | — | — |
| RLE lossless CT | 1 | 1 | 0.29 | 0.239 (0.226–0.256) | — | — |
| Enhanced CT | 1 | 100 | 52.44 | 0.294 (0.287–0.327) | 0.397 (0.394–0.415) | 0.657 (0.607–0.778) |
| 10 series, folder | 1,000 | 100 | 525.18 | 0.604 (0.592–0.711) | 0.697 (0.685–0.747) | 0.926 (0.897–1.013) |
| 10 series, ZIP | 1,000 | 100 | 299.78 | 0.830 (0.825–0.854) | 0.933 (0.914–0.941) | 1.158 (1.103–1.246) |

A dash means a single frame did not form a volume. Enhanced CT stored 100 frames in one file. The final two rows scanned 1,000 files in 10 series with identical pixel data, then opened only the first 100-slice series. Both total file count and the number of slices selected affect wait time. [Files and multi-series studies CSV](validation/performance-2422ef1c/macos-examples.csv)

## A public MR sample

[Thin-3D-T1](mr-test-data.md) contains 192 T1 MR slices in separate files at 256 × 256 pixels and 1 mm isotropic spacing. The default 2D view opens on slice 97. Each cell shows seconds for six independent imports. We enabled identity hiding before import, verified the input files against their manifest and compared all 12,582,912 voxels with an independent NIfTI reference. Matrix size, image content and file count differ between this MR series and the CT data above. Compressed file size alone cannot predict load time. [T1 MR measurements CSV](validation/performance-2422ef1c/macos-mr.csv)

| Slices | Source | MB | 2D first image | MPR, all 3 planes | 3D volume |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 192 | Folder | 48.1 | 0.319 (0.307–0.375) | 0.433 (0.429–0.462) | 0.790 (0.762–1.142) |
| 192 | ZIP | 13.1 | 0.357 (0.343–0.376) | 0.452 (0.447–0.479) | 0.810 (0.788–0.815) |

## Launch, first use and returning to a study

From the macOS launch command to the first Qt render of the empty window took **0.857 (0.852–1.056) seconds** across seven new processes with separate profiles, including the first trial at 1.056 seconds. This excludes installation, system checks for downloaded files and image loading. [Launch CSV](validation/performance-2422ef1c/macos-startup.csv)

We also created 18 APFS copies of the app and input files. We launched each copy twice and timed folder import after launch, with a fresh process and profile each time. Each row gives six pairs in seconds. The copies had distinct file identities and shared OS caches. A fresh download, reboot or graphics driver initialization may take longer. [Copy controls CSV](validation/performance-2422ef1c/macos-app-copy.csv)

| Slices | Target | New copy | Same copy, relaunched |
| ---: | :--- | ---: | ---: |
| 100 | 3D | 0.778 (0.676–0.846) | 0.596 (0.568–0.608) |
| 1,000 | 2D | 0.689 (0.675–0.851) | 0.591 (0.584–0.624) |
| 1,000 | 3D | 2.266 (2.223–2.372) | 1.789 (1.757–1.799) |

### Restore a workspace

We timed from activating the recovery button via macOS Accessibility to the first visible image. This includes reopening the source and rebuilding one saved view for one series. We excluded app launch, the wait for the prompt and user pauses. Repeated window queries affected dialog dismissal, so we checked window positions before and after timing and captured frames throughout. [Recovery CSV](validation/performance-2422ef1c/recovery.csv)

| Slices | Source | MB | 2D | MPR | 3D |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.274 (0.271–0.308) | 0.373 (0.357–0.377) | 0.586 (0.550–0.937) |
| 100 | ZIP | 30.0 | 0.323 (0.289–0.335) | 0.393 (0.377–0.411) | 0.708 (0.586–0.756) |
| 1,000 | Folder | 525.2 | 0.768 (0.724–0.937) | 1.404 (1.374–1.471) | 1.862 (1.795–1.966) |
| 1,000 | ZIP | 299.7 | 0.991 (0.934–1.046) | 1.624 (1.597–1.712) | 2.074 (2.021–2.326) |

### Time to move one slice

We stepped back and forth between slices 1 and 11 of an open 1,000-slice synthetic CT. Each of six processes waited for the current image before sending the next wheel event. All 360 steps passed checks on the slice index, slider, original pixel values and gray level at the center of the window. [Scrolling and water QA CSV](validation/performance-2422ef1c/macos-interaction.csv)

| Step | Count | Median (ms) |
| :--- | ---: | ---: |
| All steps | 360 | 17.51 |
| First ten forward steps of each run | 60 | 18.27 |
| Return to a previously viewed slice | 300 | 17.16 |

The 95th percentile from the wheel event to the next Qt frame swap after the requested slice was ready was **19.45 ms**. This measures individual steps. Rapid scrolling may combine requests, so the result cannot predict a sustained frame rate. It excludes physical mouse and monitor latency.

We also opened a synthetic water phantom in the Mac test package. The first analysis in six separate processes took a median of 219.25 ms from tool selection to the result frame. In three newly copied apps the first analysis took 257.43–262.29 ms. These timings start with the image already visible.

## Switching views in an open series

The following **source build** measurements give median seconds over six runs. The first two columns of times include building the volume after 2D. The last two reuse a volume already in memory in the same process. Each arrow covers just that switch. ZIP files have already been extracted to a temporary folder. Some view changes were faster on extracted data. The tests did not isolate file caching, disk activity or memory pressure. Use the import table above to compare opening a series for the first time. [Source measurements CSV](validation/performance-2422ef1c/performance.csv)

| Slices | Source | MB | 2D → MPR | 2D → 3D | MPR → 3D | 3D → MPR |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.190 | 0.429 | 0.395 | 0.217 |
| 100 | ZIP | 30.0 | 0.187 | 0.430 | 0.395 | 0.218 |
| 500 | Folder | 262.6 | 0.458 | 0.872 | 0.568 | 0.233 |
| 500 | ZIP | 149.9 | 0.475 | 0.862 | 0.576 | 0.238 |
| 1,000 | Folder | 525.2 | 0.792 | 1.349 | 0.746 | 0.251 |
| 1,000 | ZIP | 299.7 | 0.791 | 1.352 | 0.741 | 0.247 |
| 2,000 | Folder | 1,050.3 | 1.378 | 2.284 | 1.120 | 0.256 |
| 2,000 | ZIP | 599.5 | 1.346 | 2.266 | 1.101 | 0.255 |
| 3,600 | Folder | 1,890.6 | 3.387 | 4.676 † | 1.522 † | 0.267 |
| 3,600 | ZIP | 1,079.1 | 2.266 | 4.120 † | 2.243 † | 0.360 |

All 3D results at 3,600 slices used a labelled preview. For both 2,000 and 3,600 slices, coronal and sagittal MPR planes used a 512 × 1,024 display grid. Row spacing preserved the full distance between the first and last samples, respectively 1,499.25 and 2,699.25 mm. The underlying volumes retained all slices.

### Preparing and scanning the input

For the 1,000-slice ZIP, median input preparation took 0.285 seconds. Preparation includes listing files and extracting archives. Indexing covers the interval from the end of preparation to scan completion. The last two columns both start at import, so their times overlap. Each cell gives median seconds over 30 processes. The first-view times already include these stages.

| Slices | Source | Input prep | Indexing after prep | First listing | Import complete |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 0.013 | 0.087 | 0.073 | 0.108 |
| 100 | ZIP | 0.046 | 0.079 | 0.108 | 0.133 |
| 500 | Folder | 0.039 | 0.181 | 0.208 | 0.232 |
| 500 | ZIP | 0.156 | 0.176 | 0.319 | 0.339 |
| 1,000 | Folder | 0.072 | 0.336 | 0.392 | 0.417 |
| 1,000 | ZIP | 0.285 | 0.332 | 0.603 | 0.624 |
| 2,000 | Folder | 0.112 | 0.624 | 0.721 | 0.748 |
| 2,000 | ZIP | 0.527 | 0.636 | 1.144 | 1.172 |
| 3,600 | Folder | 0.447 | 1.101 | 1.214 | 1.550 |
| 3,600 | ZIP | 0.953 | 1.118 | 1.720 | 2.088 |

### Memory and responsiveness

Median sampled peak resident memory per process in decimal GB, six runs per cell. The last two columns kept all three tabs open. We sampled about every 50 ms including image checks. Short peaks may be missed. These figures do not establish minimum RAM or GPU memory requirements.

| Slices | Source | 2D | MPR | 3D | 2D → MPR → 3D | 2D → 3D → MPR |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 100 | Folder | 0.45 | 0.58 | 0.67 | 0.87 | 0.90 |
| 100 | ZIP | 0.43 | 0.60 | 0.66 | 0.91 | 0.92 |
| 500 | Folder | 0.45 | 1.02 | 1.64 | 1.88 | 1.94 |
| 500 | ZIP | 0.48 | 1.04 | 1.67 | 1.90 | 1.95 |
| 1,000 | Folder | 0.45 | 1.59 | 2.82 | 3.11 | 3.14 |
| 1,000 | ZIP | 0.51 | 1.60 | 2.85 | 3.12 | 3.16 |
| 2,000 | Folder | 0.47 | 2.63 | 5.21 | 5.47 | 5.49 |
| 2,000 | ZIP | 0.52 | 2.66 | 5.22 | 5.48 | 5.52 |
| 3,600 | Folder | 0.48 | 4.31 | 9.53 | 9.82 | 9.83 |
| 3,600 | ZIP | 0.51 | 4.34 | 8.77 | 8.16 | 8.94 |

For the 3,600-slice source tests, the driver paused 15 times before starting the next process when available memory dropped to 8 GiB or less. It resumed above 10 GiB. These pauses occurred outside the measurement window. We retained every completed trial. This threshold applies only to this sequence of tests.

During 3D tests with 3,600 slices, the longest interval between callbacks of a 10 ms UI timer was 1.776 seconds. A long interval can indicate a pause during loading. Click latency requires a separate measurement.

### The same pixels in six transfer syntaxes

We verified identical decoded pixels across all 100 slices of each series. Each cell gives median seconds from folder import in six fresh processes. Smaller files can still take longer to decode. This measures full local reads. Network transfer and progressive previews are outside the test. [Lossless codecs CSV](validation/performance-2422ef1c/lossless.csv)

| Lossless input | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: |
| Uncompressed | 52.5 | 0.266 | 0.361 | 0.577 |
| RLE | 30.6 | 0.270 | 0.585 | 0.878 |
| JPEG-LS | 23.8 | 0.276 | 0.679 | 0.990 |
| JPEG 2000 | 24.4 | 0.313 | 2.427 | 2.770 |
| HTJ2K | 25.7 | 0.278 | 0.605 | 0.883 |
| HTJ2K RPCL | 25.7 | 0.272 | 0.588 | 0.902 |

In this sample, lossless HTJ2K (.201) used 1.27 MB more than lossless JPEG 2000. The median time to the 2D image fell by 35 ms. The corresponding reductions for MPR and 3D were 1.823 s and 1.886 s. Results depend on image content, encoding settings and the decoder. Progressive network loading was outside this test.

<details>
<summary>Direct opening times in the source environment</summary>

From import to a ready view inside the app in median seconds. For 2D and MPR we waited for Qt to submit the frame. For 3D we waited until the native viewport was ready for export. We then checked pixels, the three plane grids or the rendered VTK front buffer.

| Slices | Source | MB | 2D first image | MPR, all 3 planes | 3D volume |
| ---: | :--- | ---: | ---: | ---: | ---: |
| 100 | Folder | 52.5 | 0.268 | 0.365 | 0.544 |
| 100 | ZIP | 30.0 | 0.294 | 0.389 | 0.620 |
| 500 | Folder | 262.6 | 0.402 | 0.721 | 1.101 |
| 500 | ZIP | 149.9 | 0.508 | 0.823 | 1.221 |
| 1,000 | Folder | 525.2 | 0.589 | 1.264 | 1.769 |
| 1,000 | ZIP | 299.7 | 0.795 | 1.458 | 1.968 |
| 2,000 | Folder | 1,050.3 | 0.912 | 2.143 | 3.001 |
| 2,000 | ZIP | 599.5 | 1.329 | 2.572 | 3.406 |
| 3,600 | Folder | 1,890.6 | 1.633 | 3.642 | 6.080 † |
| 3,600 | ZIP | 1,079.1 | 2.229 | 4.391 | 6.227 † |

</details>

## How we measured

- Mac import, individual file, multi-series, launch, copy and recovery tests used instrumented copies from a local DMG. Each copy used `LSBackgroundOnly` and a test launcher to select views and prevent focus or pointer capture. We re-signed them ad hoc without notarization and verified the packaged Python archive, native code section and 1,694 other files and links.
- A 1,440 × 900 point window on the built-in 2× display yielded 2,880 × 1,800 pixels. We captured only the test window, up to 60 frames per second. The first qualifying frame matched at least 94% of selected samples in each region against a separately captured reference, with a tolerance of 24 levels per RGB channel. We kept checking for about 2 seconds and took four additional stills per trial. Across 180 CT series imports, 66 file and multi-series cases and 36 MR imports we checked 34,589 frames from first match onward, alongside app state checks. Window capture adds overhead.
- The source environment used Python 3.13.14, Qt 6.11.3 and VTK 9.5.2. Qt Quick used Metal and VTK used OpenGL GPU volume rendering. Each of five routes ran in a fresh process. Import began about 400 ms after the first window render. We alternated which input ran first. Individual files and lossless encodings were tested separately. Windows performance, PACS transfers and mixed clinical studies were outside this measurement.
- In the Mac import CSV, `visible_ms` runs from sending the import signal to capturing the requested view. The app measures `data_ready_ms` from receiving that signal until a timer detects readiness. In 5 of 90 3D trials the screen measurement was up to 9 ms shorter than the time to detect export readiness. Both boundaries differ, so subtracting the two durations cannot isolate rendering time. In the source CSV, only the first view has `from_drop_ms`. Each `view_ms` times that view alone. Rows in a process repeat its sampled peak resident memory. CSVs use milliseconds and bytes.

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
