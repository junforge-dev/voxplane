# VoxPlane 2.15 · Opening large CT studies

[简体中文](performance.md) · [Compare folders and ZIPs](https://junforge-dev.github.io/voxplane/en-us/performance.html) · [Individual runs (CSV)](validation/performance-215/import.csv) · [2.14 archive](https://github.com/junforge-dev/voxplane/blob/v2.14.0/docs/performance.en.md)

The same 3,600-slice synthetic CT occupied 1.891 GB in a folder and 1.079 GB in a ZIP. **On Apple M5, the first image appeared in 0.418 s and 1.108 s respectively.** Completing the scan and verifying the first image took 1.740 s and 2.448 s from import. Slice order can change while the scan runs. Wait for the full series before reconstructing.

## Reading the results

Times are **median seconds from import**, including reads and any ZIP extraction up to that point. Each column starts at zero.

- **First image** and **Ready** come from the same run. The test opens 2D as soon as the series appears, checks displayed pixels, then matches the first image to its source once scanning completes.
- **2D after scan**, **MPR** and **3D** each run in a fresh process. The selected view opens after scanning. MPR requires all three views to display images. The test times 3D until export is available and checks rendered pixels. Results can vary across independent runs.
- The app was open with an empty workspace. Startup and file selection were excluded. File caches were retained. Each synthetic HU CT slice was 512 × 512 with 0.75 mm isotropic spacing. Folder and ZIP order alternated. Files matched byte for byte after extraction.

## Apple M5 · 32 GiB · Metal

macOS 27.2.1, 1440 × 900 window at 2× scale. Six runs per route using the 2.15 viewer at [89b45ffb](https://github.com/junforge-dev/voxplane/commit/89b45ffb8d9f88604cc6d381178e5a1df6ed746e). Subsequent changes before release affected the updater, tutorials, text and website. Image reading and reconstruction code remained unchanged.

| Slices | Input | First image | Ready | 2D after scan | MPR | 3D |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 3,600 | Folder · 1.891 GB | **0.418** | 1.740 | 1.606 | 3.703 | 4.522 |
| 3,600 | ZIP · 1.079 GB | **1.108** | 2.448 | 2.299 | 4.215 | 5.214 |
| 1,000 | Folder · 525.2 MB | **0.308** | 0.729 | 0.584 | 1.140 | 1.592 |
| 1,000 | ZIP · 299.8 MB | **0.494** | 0.913 | 0.771 | 1.335 | 1.760 |
| 100 | Folder · 52.5 MB | **0.266** | 0.293 | 0.259 | 0.360 | 0.646 |
| 100 | ZIP · 30.0 MB | **0.277** | 0.305 | 0.275 | 0.373 | 0.592 |

## Windows Server 2022 · 16 GiB · Qt software rendering

[Windows run on release commit 7de0a455](https://github.com/junforge-dev/voxplane/actions/runs/52543877718). A 1440 × 900 window at 1× scale. Six runs for First image and Ready, four for each other route. Hardware, renderers and host environments differ between these machines.

| Slices | Input | First image | Ready | 2D after scan | MPR | 3D |
| ---: | :--- | ---: | ---: | ---: | ---: | ---: |
| 3,600 | Folder · 1.891 GB | **0.942** | 4.642 | 4.481 | 10.876 | 12.100 |
| 3,600 | ZIP · 1.079 GB | **3.690** | 9.924 | 10.675 | 16.525 | 17.813 |
| 1,000 | Folder · 525.2 MB | **0.574** | 1.733 | 1.417 | 3.070 | 4.957 |
| 1,000 | ZIP · 299.8 MB | **1.221** | 2.382 | 2.189 | 3.859 | 5.750 |
| 100 | Folder · 52.5 MB | **0.512** | 0.575 | 0.481 | 0.695 | 1.596 |
| 100 | ZIP · 30.0 MB | **0.592** | 0.656 | 0.557 | 0.757 | 1.729 |

## Variation and memory at 3,600 slices

MPR used all 3,600 slices. The 3D preview used 2,048 slices on Mac and 1,791 on the Windows test machine. The test checked the preview notice and texture dimensions. Both smaller volumes retained their full 3D resolution.

| Host | First image range (s) | MPR range (s) | 3D range (s) | Median sampled peak RSS in 3D |
| :--- | ---: | ---: | ---: | ---: |
| Mac · Folder | 0.404–0.431 | 3.553–4.005 | 4.447–4.824 | 8.05 GiB |
| Mac · ZIP | 1.101–1.129 | 4.196–4.373 | 5.160–5.478 | 8.02 GiB |
| Windows · Folder | 0.904–0.973 | 10.480–11.153 | 11.952–12.686 | 7.39 GiB |
| Windows · ZIP | 3.191–4.465 | 16.305–17.654 | 16.935–19.006 | 7.39 GiB |

Periodic resident memory samples may miss brief spikes. GPU memory is separate. Large 3D views can still pause briefly. The longest Qt event gap on the Windows runner was 976 ms. Pixel encoding, file count, storage and GPU can all affect results.

## Release build check

We repeated the 3,600-slice test on the same Mac using [release commit 7de0a455](https://github.com/junforge-dev/voxplane/tree/v2.15.0) and an external display at 1× scale with a 1440 × 900 window. Three runs per route were followed by six additional alternating first-image trials per input. The medians cover nine runs each for First image and Ready and three per remaining column. [All 36 runs](validation/performance-215/mac-release.csv)

| Input | First image | Ready | 2D after scan | MPR | 3D |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Folder | **0.398** | 1.718 | 2.057 | 4.007 | 5.075 |
| ZIP | **1.281** | 2.659 | 3.977 | 4.836 | 6.456 |

All 18 first images matched their source after scanning. First images took 0.371–0.650 s from the folder. One ZIP run took 7.058 s and displayed its first image only after scanning finished. The other eight took 1.229–1.657 s. One folder run took 8.233 s to reach 3D. The causes of the two delays remain unknown. These trials are separate from the six-run benchmark above.

## Repeat on your machine

From a desktop session with native graphics, run this command in the repository root. It creates a synthetic 100-slice CT.

```sh
uv run --locked --group dev python tests/manual/benchmark_study.py build/ct-215.json --slices 100 --hu --repeats 2 --live-repeats 2 --routes 2d-mpr-3d mpr 3d
```

For the full set, use `--slices 3600 1000 100` and `--live-repeats 6`. Set `--repeats` to 6 on Mac or 4 on Windows. Use a fresh output path, allow space for temporary files and keep the window visible. The [previous report](https://github.com/junforge-dev/voxplane/blob/v2.14.0/docs/performance.en.md) also covers single files, codecs and view switching.

[Release checks and 3D Slicer comparison](validation/voxplane-215-release.md)
