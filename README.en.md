# VoxPlane · DICOM viewer

[简体中文](README.md) · [Website](https://junforge-dev.github.io/voxplane/en-us/) · [Download](#download) · [Quick start](https://junforge-dev.github.io/voxplane/en/quick-start.html) · [Demo](https://junforge-dev.github.io/voxplane/assets/voxplane-en.mp4?v=2.14.0) · [Manual](https://junforge-dev.github.io/voxplane/en/)

**First image in 0.565 seconds for a 1,000-slice CT.** From a ZIP, it took 0.771 seconds including extraction. Both 2.14.0 installers are under 85 MB. View, reconstruct and measure CT, MR and PET scans locally.

[Files and PACS](#import-and-formats) · [MPR and 3D](#viewing-and-reconstruction) · [PET/CT](#fusion-and-quantification) · [ROI and masks](#measurement-and-segmentation) · [AI and batch](#research-and-batch-analysis) · [QA and export](#quality-assurance-and-export) · [Workspaces](#workspaces-and-settings)

| CT input | First 2D (s) | MPR (s) | 3D (s) |
| :--- | ---: | ---: | ---: |
| 1,000 slices · 525 MB folder | **0.565** | 1.195 | 1.570 |
| 1,000 slices · 300 MB ZIP | **0.771** | 1.376 | 1.787 |
| 3,600 slices · 1.89 GB folder | **1.479** | 4.055 | 4.671* |
| 3,600 slices · 1.08 GB ZIP | **2.268** | 4.348 | 5.990* |

Measured with the 2.14.0 viewer code on an Apple M5 with 32 GiB and synthetic CT. App open, file cache retained. Each median covers six runs from import through a complete scan to opening the chosen view. \* For 3,600 slices, 3D uses a 2,048-slice preview. All original slices remain available in 2D. [Methods and repeat measurements](docs/performance.en.md)

## Download

**2.14.0** · [macOS · Apple silicon · 80.2 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-macos-arm64.dmg) · [Windows x64 · Installer · 84.5 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-setup.exe) · [Portable · 124.1 MB](https://github.com/junforge-dev/voxplane/releases/download/v2.14.0/VoxPlane-2.14.0-windows-x64-portable.exe)

The Mac build is ad hoc signed and **has no Apple notarization**. macOS may block the first launch. The Apple silicon build requires macOS 15 or later. Windows builds are unsigned. Back up workspaces and keep the source images before upgrading. [Release notes and checksums](https://github.com/junforge-dev/voxplane/releases/tag/v2.14.0)

## Find a feature

| Linked MR planes | PET/CT fusion |
| :---: | :---: |
| [<img src="docs/screenshots/2.14/reader-dark-en-US.png" alt="Axial, coronal and sagittal MR views" width="420">](docs/screenshots/2.14/reader-dark-en-US.png) | [<img src="docs/screenshots/en/05-pet-ct-fusion-voxplane-2.6.0.png" alt="CT, PET, fusion and PET MIP" width="420">](docs/screenshots/en/05-pet-ct-fusion-voxplane-2.6.0.png) |

### Import and formats

- [Local files](https://junforge-dev.github.io/voxplane/en/local-import.html) — Drop files, folders, ZIP, RAR, 7z, TAR or GZ archives together. Add slices, skip duplicates and bookmark folders.
- [PACS](https://junforge-dev.github.io/voxplane/en/pacs.html) — Query and retrieve via DICOMweb (QIDO-RS, WADO-RS) or DIMSE (C-ECHO, C-FIND, C-MOVE and a C-STORE receiver during import).
- [Image types](https://junforge-dev.github.io/voxplane/en/supported-images.html) — Classic and Enhanced CT/MR, static or whole-body PET, and color 2D images. Browse [Enhanced MR](https://junforge-dev.github.io/voxplane/en/mr.html) by echo, diffusion direction, b-value and phase.
- [2.15.0 release candidate](docs/image-support.md) — Open 2D during import. View CR, DX for presentation, ES endoscopy stills, XC photos, SC captures, US ultrasound, classic XA and RF. Step through supported grayscale or color DICOM clips, pause to annotate and save one frame as PNG.
- [Compression and tags](docs/compressed-dicom.md) — Decode RLE, JPEG, JPEG-LS, JPEG 2000 and full HTJ2K frames. Inspect DICOM tags, transfer syntax and lossy compression history.

### Viewing and reconstruction

- [2D tools](https://junforge-dev.github.io/voxplane/en/2d.html) — Drag series between viewports, jump to a slice, play cine loops, browse a [CT or MR montage](https://junforge-dev.github.io/voxplane/en/montage.html), change window and level, invert, apply color maps, zoom, rotate and flip. Press F12 to hide the side panels.
- [Series comparison](https://junforge-dev.github.io/voxplane/en/compare2d.html) — Scroll 2–4 series together in 2D or compare two MPR sets in six panes. Link position and rotation independently. Check anatomical alignment manually.
- [Multiplanar reconstruction](https://junforge-dev.github.io/voxplane/en/mpr.html) — Orthogonal and oblique MPR, linked crosshairs, a four-pane layout with 3D and adjustable MIP, MinIP, Mean and Sum slabs.
- [Curved planar reformation](https://junforge-dev.github.io/voxplane/en/cpr.html) — Edit multiple CPR paths in CT or MR, inspect cross-sections and measure along a path.
- [3D rendering](https://junforge-dev.github.io/voxplane/en/volume.html) — Explore CT, MR and PET volumes. CT offers 20 presets, table removal and freehand cropping. Reconstruction requires regular spatial sampling.
- [4D CT](https://junforge-dev.github.io/voxplane/en/4d.html) — Compare matched classic CT phases at the same location. Version 2.14.0 uses separate series. The 2.15.0 candidate also recognizes complete, explicitly labeled phases within one series.

[2.15.0 candidate gallery](docs/screenshots/README.md) · Screenshots with synthetic images

| 4D CT · Phase 3 of 5 | Ultrasound · Clip 1, frame 13 of 24 |
| :---: | :---: |
| [<img src="src/voxplane/qml/assets/help/en/tutorials/4d-playback-voxplane-2.15.0.png" alt="Review five CT phases at a fixed position" width="420">](src/voxplane/qml/assets/help/en/tutorials/4d-playback-voxplane-2.15.0.png) | [<img src="docs/screenshots/2.15/cine-13-en-US.png" alt="Ultrasound source frame at 600 ms" width="420">](docs/screenshots/2.15/cine-13-en-US.png) |

### Fusion and quantification

- [PET/CT fusion](https://junforge-dev.github.io/voxplane/en/fusion.html) — Link CT, PET, fused images and PET MIP. Locate peak uptake from the projection, inspect fused 3D and adjust [rigid registration](https://junforge-dev.github.io/voxplane/en/registration.html) manually.
- [SUV measurements](https://junforge-dev.github.io/voxplane/en/pet-units.html) — Adjust PET color, intensity and blend independently. Use SUVbw when metadata permits conversion, or work in source units.

### Measurement and segmentation

- [Measurement and annotation](https://junforge-dev.github.io/voxplane/en/measurement.html) — Measure lengths, angles, curves and rectangular, elliptical or freehand ROIs. Add [arrows and text](https://junforge-dev.github.io/voxplane/en/annotation.html), [copy objects and undo edits](https://junforge-dev.github.io/voxplane/en/measurement-edit.html).
- [ROI](https://junforge-dev.github.io/voxplane/en/measurement-roi.html) / [VOI](https://junforge-dev.github.io/voxplane/en/voi.html) — Inspect area, volume, mean, standard deviation, minimum and maximum. Convert a freehand ROI to a single-slice mask.
- [3D segmentation](https://junforge-dev.github.io/voxplane/en/segmentation.html) — Set absolute or percentage thresholds, paint, erase, keep or remove connected components and [refine multiple regions](https://junforge-dev.github.io/voxplane/en/interaction.html).
- [3D Slicer exchange](https://junforge-dev.github.io/voxplane/en/segmentation.html) — Import binary DICOM SEG, `.seg.nrrd` or integer NRRD label maps matching the source grid. Export volumes and masks for further editing.

### Research and batch analysis

- [Optional local AI](https://junforge-dev.github.io/voxplane/en/ai-setup.html) — Segment CT organs and generate kidney cyst candidate masks with TotalSegmentator. Review lung nodule boxes and scores from MONAI.
- [Radiomics](https://junforge-dev.github.io/voxplane/en/segmentation.html) — Install PyRadiomics independently to extract features from CT and aligned 3D masks. Draw or import a mask before analyzing a nodule candidate.
- [CT batch statistics](https://junforge-dev.github.io/voxplane/en-us/features.html#research) — Choose segments or VOIs from a workspace or supply a CSV manifest. Preview rows, compute volumes and HU statistics, add radiomics, resume jobs and export research CSV files. [Try a synthetic dataset](docs/examples/ct-batch)

| Local organ segmentation | CT batch preview |
| :---: | :---: |
| [<img src="src/voxplane/qml/assets/help/en/tutorials/organ-segmentation-voxplane-2.8.0.png" alt="Review contours across three planes" width="460">](src/voxplane/qml/assets/help/en/tutorials/organ-segmentation-voxplane-2.8.0.png) | [<img src="docs/screenshots/2.14/batch-en-US.png" alt="Check sample rows before running" width="350">](docs/screenshots/2.14/batch-en-US.png) |

### Quality assurance and export

- [CT quality assurance](https://junforge-dev.github.io/voxplane/en/water-qa.html) — Measure [water CT number and uniformity](https://junforge-dev.github.io/voxplane/en/qa-water.html), [noise in water](https://junforge-dev.github.io/voxplane/en/qa-noise.html) and [air outside the phantom](https://junforge-dev.github.io/voxplane/en/qa-air.html).
- [Resolution and slice thickness](https://junforge-dev.github.io/voxplane/en/mtf.html) — Inspect X/Y curves, MTF50 and MTF10 with [MTF](https://junforge-dev.github.io/voxplane/en/point-mtf.html) and measure [FWHM and slice thickness](https://junforge-dev.github.io/voxplane/en/ramp-fwhm.html).
- [SR and GSPS review](https://junforge-dev.github.io/voxplane/en-us/features.html#documents) — Step through supported measurements, graphics and text linked to original single-frame images in read-only 2D views.
- [Image export](https://junforge-dev.github.io/voxplane/en/export.html) — Save a viewport or tab as PNG/JPEG, all slices as PNG, or DICOM with original or anonymized metadata. Anonymized DICOM retains every frame in each source file. Check all frames for text and faces before sharing.
- [Measurement reports](https://junforge-dev.github.io/voxplane/en/measurement-report.html) — Save CSV or illustrated PDF reports, DICOM SEG and TID 1500 SR. SEG and SR retain patient identity and image references.

### Workspaces and settings

- [Save and resume](https://junforge-dev.github.io/voxplane/en/workspace.html) — Detach tabs into windows, reopen closed tabs, recover interrupted sessions and relink source images. Find results from closed tabs and jump back to the source.
- [Personalization](https://junforge-dev.github.io/voxplane/en/settings.html) — Choose dark, graphite, light or system appearance. Customize scale, toolbars, [mouse and keyboard shortcuts](https://junforge-dev.github.io/voxplane/en/shortcuts.html), [window presets and color maps](https://junforge-dev.github.io/voxplane/en/colormap.html), [overlays and scales](https://junforge-dev.github.io/voxplane/en/corners.html). Use Simplified Chinese, English or Brazilian Portuguese, or [add a language pack](https://junforge-dev.github.io/voxplane/en/language-packs.html).

[FAQ](https://junforge-dev.github.io/voxplane/en/faq.html) · [Feature gallery](https://junforge-dev.github.io/voxplane/en-us/features.html) · [Supported images](https://junforge-dev.github.io/voxplane/en/supported-images.html) · [Offline manual ZIP](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip) · Run from source with `uv run --locked voxplane`
