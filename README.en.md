# VoxPlane · Lightweight DICOM viewer

[简体中文](README.md) · [Website](https://junforge-dev.github.io/voxplane/en-us/) · [60-second demo](https://junforge-dev.github.io/voxplane/assets/voxplane-en.mp4?v=2.14.0) · [Manual](https://junforge-dev.github.io/voxplane/en/)

**First image in 0.565 seconds for a 1,000-slice CT.** The same study took 0.771 seconds from a ZIP, including extraction. View CT, MR and PET/CT locally on macOS and Windows. Routine viewing needs no AI setup.

| CT slices | Input | First 2D image | All 3 MPR planes | 3D rendering |
| ---: | :--- | ---: | ---: | ---: |
| 1,000 | 525 MB folder | **0.565 s** | 1.195 s | 1.570 s |
| 1,000 | 300 MB ZIP | **0.771 s** | 1.376 s | 1.787 s |
| 3,600 | 1.89 GB folder | **1.479 s** | 4.055 s | 4.671 s* |
| 3,600 | 1.08 GB ZIP | **2.268 s** | 4.348 s | 5.990 s* |

Synthetic CT on an Apple M5 with 32 GiB. App open, file cache retained. Each cell is the median of six independent imports. \* At 3,600 slices, 3D showed a 2,048-slice preview. All original slices remained available in 2D. [Results and methods](docs/performance.en.md)

## Download 2.14.0

[macOS · Apple silicon · 80.2 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-macos-arm64.dmg) · [Windows x64 · Installer · 84.5 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-setup.exe) · [Portable · 124.1 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-portable.exe)

The Mac app is ad hoc signed and **not notarized by Apple**. macOS may block the first launch. We recommend macOS 15 or later. Windows builds are unsigned. Back up workspaces and keep the original images before upgrading. [Release notes and checksums](https://github.com/junforge-dev/voxplane/releases/tag/v2.14.0)

![Linked MR planes and layout controls in the dark theme](docs/screenshots/2.14/reader-dark-en-US.png)

## Features

- **Import and compare** — Drop in DICOM files or archives, query PACS over DICOMweb or DIMSE, and compare linked views. Supports Enhanced CT/MR and [full-frame HTJ2K](docs/compressed-dicom.md).
- **Reconstruct and fuse** — Explore MPR, curved planar reformats, 3D volumes, 4D CT playback across phase series, PET/CT fusion and SUV measurements.
- **Measure and segment** — Measure distances and angles, inspect ROI and VOI statistics and edit 3D masks. Local AI segmentation and radiomics tools are optional.
- **Check image quality** — Analyze water phantoms, noise, MTF and FWHM. Review DICOM SR measurements and GSPS annotations.
- **Save and export** — Resume a workspace, jump from results to source images, run CT batch statistics and export PDF, CSV, DICOM SEG or SR.

| Workspace results | CT batch statistics |
| :---: | :---: |
| [![Select saved CT regions](docs/screenshots/2.14/results-en-US.png)](docs/screenshots/2.14/results-en-US.png) | [![Review the sample table before running](docs/screenshots/2.14/batch-en-US.png)](docs/screenshots/2.14/batch-en-US.png) |

[Feature gallery](https://junforge-dev.github.io/voxplane/en-us/features.html) · [Supported images](docs/image-support.md) · [Offline manual ZIP](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip) · Run from source `uv run --locked voxplane`
