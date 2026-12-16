# VoxPlane local viewing performance

[简体中文](performance-bf61adcf.md) · [English](performance-bf61adcf.en.md) · [Offline report in Chinese](validation/performance-bf61adcf/performance.html) · [Individual imports](validation/performance-bf61adcf/import.csv) · [All groups](validation/performance-bf61adcf/groups.csv)

A 1,000-slice CT folder occupied 525.17 MB and took 0.567 s to open the first 2D frame. The same files in a 299.75 MB ZIP took 0.777 s, including extraction. **File count, slice count and pixel encoding all affect the wait.**

Measured on 17 December 2026 in Shanghai time, on a 10-core Apple M5 Mac with 32 GiB of memory and macOS 27.2.1. We used [VoxPlane development build bf61adcf](https://github.com/junforge-dev/voxplane/commit/bf61adcfd44c6528dcadef0e90e9d4a2714b0538) and Isotome `557b6b88`. The published 2.13.0 packages predate this build.

## Time from import to a ready image

The app was running with an empty workspace. **Each cell gives median seconds (minimum–maximum) for six independent opens.** Timing began on submission of a file, folder or ZIP. The target view opened as soon as scanning finished. Each column includes scanning and, for ZIP, extraction. The columns are separate trials. MB and GB are decimal.

| Frames | Input | MB | 2D first image | MPR, all 3 planes | 3D volume |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 100 | CT folder | 52.52 | 0.261 (0.256–0.271) | 0.350 (0.325–0.361) | 0.550 (0.511–0.706) |
| 100 | CT ZIP | 29.97 | 0.279 (0.271–0.291) | 0.361 (0.359–0.370) | 0.553 (0.537–0.588) |
| 500 | CT folder | 262.58 | 0.393 (0.389–0.412) | 0.773 (0.681–0.894) | 1.013 (0.992–1.206) |
| 500 | CT ZIP | 149.87 | 0.496 (0.491–0.501) | 0.807 (0.804–0.821) | 1.114 (1.097–1.171) |
| 1,000 | CT folder | 525.17 | 0.567 (0.557–0.642) | 1.177 (1.159–1.566) | 1.591 (1.569–1.988) |
| 1,000 | CT ZIP | 299.75 | 0.777 (0.769–0.818) | 1.387 (1.379–1.417) | 1.791 (1.786–1.806) |
| 2,000 | CT folder | 1,050.33 | 0.896 (0.888–1.061) | 2.388 (2.065–2.906) | 2.736 (2.665–3.530) |
| 2,000 | CT ZIP | 599.50 | 1.343 (1.324–1.385) | 2.510 (2.470–2.568) | 3.181 (3.139–3.225) |
| 3,600 | CT folder | 1,890.60 | 1.720 (1.404–1.760) | 4.670 (3.503–5.059) | 6.081 (5.135–6.375) † |
| 3,600 | CT ZIP | 1,079.10 | 2.247 (2.207–2.315) | 4.322 (4.297–5.079) | 6.233 (5.953–6.696) † |

Each folder contained one synthetic series of 512 × 512, 16-bit CT images at 0.75 mm isotropic spacing, one uncompressed DICOM file per slice. The ZIP used DEFLATE level 6 and contained identical files. The largest case occupied 1.89 GB as a folder or 1.08 GB as a ZIP. Extraction also requires temporary disk space. We tested up to 3,600 slices without establishing a maximum supported size.

† On this Mac, 3D at 3,600 slices used a **512 × 512 × 2,048 preview**. All source slices remained accessible in 2D. The long axis of the coronal and sagittal MPR planes was sampled at up to 1,024 points, preserving the physical span.

### Why we repeated the 3,600-slice MPR case

The initial schedule interleaved different sizes and views. Folder times varied substantially. We followed up with 12 consecutive pairs using two fresh processes per pair. Each input went first six times. Both sets of results are shown. [Paired observations](validation/performance-bf61adcf/paired-mpr.csv)

| Input | First 6 | Additional 12 | Scan and extraction in the additional 12 |
| :--- | ---: | ---: | ---: |
| Folder | 4.670 (3.503–5.059) | 3.509 (3.484–4.970) | 1.245 (1.233–1.601) |
| ZIP | 4.322 (4.297–5.079) | 4.350 (4.301–4.560) | 2.085 (2.053–2.262) |

The folder was faster in 11 of the 12 pairs. The median paired ZIP overhead was 0.848 s overall and 0.830 s for the scan stage. The order and mix of files in a session can vary, so a single run is a poor basis for comparing inputs.

## Single files, multiple series and public MR

| Frames | Input | MB | 2D first image | MPR, all 3 planes | 3D volume |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 1 | Single CT file | 0.53 | 0.225 (0.212–0.236) | — | — |
| 100 | Enhanced CT file | 52.44 | 0.275 (0.270–0.279) | 0.362 (0.353–0.366) | 0.558 (0.531–0.569) |
| 10 × 100 | 10 CT series · folder | 525.18 | 0.587 (0.579–0.694) | 0.677 (0.670–0.784) | 0.937 (0.853–1.021) |
| 10 × 100 | 10 CT series · ZIP | 299.78 | 0.796 (0.783–0.803) | 0.880 (0.876–0.918) | 1.098 (1.059–1.112) |
| 192 | T1 MR folder | 48.08 | 0.305 (0.295–0.351) | 0.436 (0.401–0.509) | 0.736 (0.731–0.839) |
| 192 | T1 MR ZIP | 13.07 | 0.323 (0.318–0.342) | 0.436 (0.430–0.440) | 0.760 (0.747–0.768) |

- A single CT image has no volume to reconstruct. The enhanced CT file contains 100 frames, which can open directly in MPR or 3D.
- In the 10-series case, we scanned 1,000 files and opened one selected 100-slice series.
- [Thin-3D-T1](mr-test-data.md) contains 192 public T1 MR images at 256 × 256 with 1 mm spacing. The first image was slice 97. Identity display was disabled. All 12,582,912 voxels matched an independent NIfTI reference.

## The same pixels in six lossless encodings

Each folder contained the same 100 CT slices, one per file. We verified equality of all decoded pixels and rotated the order of encodings. Each view was opened six times per encoding. The uncompressed reference was measured again for this comparison. [108 trials](validation/performance-bf61adcf/codecs.csv)

| Lossless encoding | MB | 2D | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: |
| Uncompressed | 52.52 | 0.260 (0.256–0.300) | 0.352 (0.347–0.359) | 0.561 (0.548–0.820) |
| RLE | 30.64 | 0.263 (0.255–0.306) | 0.561 (0.558–0.566) | 0.786 (0.756–0.949) |
| JPEG-LS | 23.78 | 0.262 (0.246–0.266) | 0.671 (0.660–0.673) | 0.901 (0.884–1.141) |
| JPEG 2000 | 24.41 | 0.300 (0.278–0.307) | 2.391 (2.384–2.396) | 2.679 (2.630–2.870) |
| HTJ2K (.201) | 25.69 | 0.263 (0.261–0.296) | 0.583 (0.579–0.589) | 0.809 (0.772–0.952) |
| HTJ2K RPCL (.202) | 25.70 | 0.262 (0.259–0.306) | 0.581 (0.576–0.598) | 0.816 (0.793–1.066) |

On these files, lossless HTJ2K (.201) took 1.809 s less than lossless JPEG 2000 for MPR and 1.870 s less for 3D. The reader used complete local frames. Network transfer and progressive display were outside this test.

## Empty window startup

| App copy | First window frame | Separate time to open 100 CT slices in 3D |
| :--- | ---: | ---: |
| First launch | 1.690 (1.642–1.742) | 0.626 (0.610–0.664) |
| Relaunch | 0.887 (0.862–0.893) | 0.547 (0.515–0.564) |

We launched six new APFS copies twice each with empty settings and separate QML caches. Startup runs from the launch request to the first window frame callback. Opening the 100-slice CT folder was timed separately. System caches were retained. We did not simulate a reboot or download quarantine prompts. [12 launches](validation/performance-bf61adcf/launch.csv)

## Memory use on long series

Values are in GiB. We sampled process resident memory about every 10 ms from import through image verification. Each view shows the median peak of six runs. The last column gives the highest sample across all views and repeats for that input. These figures include the application and may miss brief peaks. They do not establish minimum system requirements.

| Slices and input | 2D | MPR | 3D | Highest sample |
| :--- | ---: | ---: | ---: | ---: |
| 100 CT folder | 0.45 | 0.57 | 0.65 | 0.66 |
| 100 CT ZIP | 0.46 | 0.58 | 0.65 | 0.67 |
| 500 CT folder | 0.46 | 0.97 | 1.53 | 1.55 |
| 500 CT ZIP | 0.45 | 0.97 | 1.52 | 1.55 |
| 1,000 CT folder | 0.46 | 1.48 | 2.64 | 2.65 |
| 1,000 CT ZIP | 0.47 | 1.48 | 2.65 | 2.65 |
| 2,000 CT folder | 0.46 | 2.46 | 4.85 | 4.85 |
| 2,000 CT ZIP | 0.47 | 2.47 | 4.86 | 4.86 |
| 3,600 CT folder | 0.48 | 4.03 | 8.65 | 8.85 |
| 3,600 CT ZIP | 0.49 | 4.04 | 7.32 | 8.32 |
| 192 T1 MR folder | 0.40 | 0.51 | 0.50 | 0.54 |
| 192 T1 MR ZIP | 0.44 | 0.48 | 0.52 | 0.54 |

## Interaction during the first 3D render

We compared source builds before and after moving 3D range calculation to a background thread. Each build had one 100-slice warm-up. We alternated the builds and recorded the longest interval between UI timer callbacks during each 3D open. These are medians across six pairs. For total opening time, use the package results above. [Source comparison](validation/performance-bf61adcf/responsiveness.csv)

| Slices | 2422ef1c | bf61adcf |
| :--- | ---: | ---: |
| 100 | 141 ms | 130 ms |
| 1,000 | 426 ms | 302 ms |
| 3,600 | 735 ms | 434 ms |

All 19 pairs, including the warm-up, had matching pixel digests. The first warm-up of the new development interpreter took 20.37 s from opening 3D to a ready view while it loaded dynamic libraries. The warm-up is recorded separately. None of the six new app copies reproduced that delay.

## Method and scope

- We used an isolated timing copy from the local installer, verifying the Python module archive, native code section and 1,694 other files and links. The copy adds a background timing entry point and an ad hoc signature. The Mac was connected to power, with Low Power Mode off and the file cache retained. The screen was locked. Rendering used Cocoa, Metal and native VTK. The window was 1,440 × 900 at 2× Retina scale, with a 1,556 × 1,596 pixel 3D viewport.
- For 2D and MPR, we waited for the required views, timed the next Qt frame callback, then checked the window image. MPR required all three planes. For 3D, we timed export readiness, then read the rendered front buffer without re-rendering. These measurements end inside the app and exclude panel latency.
- The groups contain 276 independent imports, 24 additional large-series opens, 108 encoding trials and 12 launches. Each run checked process exit and temporary image, archive and lock cleanup. The timings do not cover Windows desktops, mobile devices, network access or other hardware.
- Download the [offline report in Chinese](validation/performance-bf61adcf/performance.html) and open it locally to change slice count, inspect variation, save CSVs or print a two-page summary. It requires no connection.
- [Earlier results and reproduction commands](performance.en.md) cover external window observations, workspace recovery, scrolling and switching views in `2422ef1c`. The two sets use different endpoints. Keep them separate. The scripts can generate synthetic data locally.
