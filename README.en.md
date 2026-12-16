<p align="center">
  <img src="src/voxplane/qml/assets/brand/voxplane-mark.svg" width="80" alt="VoxPlane logo">
</p>

# VoxPlane

[简体中文](README.md) | [English](README.en.md)

[Product website](https://junforge-dev.github.io/voxplane/en-us/) · [Online manual](https://junforge-dev.github.io/voxplane/en/) · [Offline manual (ZIP)](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip)

VoxPlane is an open-source desktop DICOM viewer. Browse CT, MR and PET studies, reconstruct and fuse images, measure regions and refine masks. Export selected results to PDF or research CSV. No AI setup is required for viewing.

[macOS · Apple Silicon](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-macos-arm64.dmg) · [Windows · Installer](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-windows-x64-setup.exe) · [Windows · Portable](https://github.com/junforge-dev/voxplane/releases/download/v2.13.0/VoxPlane-2.13.0-windows-x64-portable.exe) · [Releases](https://github.com/junforge-dev/voxplane/releases)

[2.13.0 release notes](docs/releases/v2.13.0.md) · [Watch the 60-second demo](https://junforge-dev.github.io/voxplane/assets/voxplane-en.mp4?v=2.13.0)

**Installation and upgrades**  Upgrade directly from 2.10.0. Back up workspaces and keep the source images. The Mac build requires Apple silicon. It is ad hoc signed and not notarized by Apple. macOS may block the first launch. Some bundled components target macOS 15. Earlier versions are untested. The macOS 14+ requirement below applies only to the optional AI tools.

![Linked MR planes](docs/screenshots/2.13/reader-dark-en-US.png)

## Local viewing speed

On an Apple M5 Mac with 32 GiB of memory, we timed synthetic CT and public T1 MR studies in development build `39821751`. Each cell shows **median seconds from import to the first frame ready in the app** across six independent opens. The app was already running. Each view includes scanning, plus extraction for ZIP. We kept the system file cache.

| Frames | Input | MB | 2D first image | MPR, all 3 planes | 3D volume |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 1 | Single CT file | 0.53 | 0.225 | — | — |
| 100 | Enhanced CT file | 52.44 | 0.277 | 0.364 | 0.564 |
| 192 | T1 MR folder | 48.08 | 0.303 | 0.440 | 0.751 |
| 192 | T1 MR ZIP | 13.07 | 0.320 | 0.429 | 0.758 |
| 100 | CT folder | 52.52 | 0.263 | 0.349 | 0.552 |
| 100 | CT ZIP | 29.97 | 0.277 | 0.363 | 0.571 |
| 1,000 | CT folder | 525.17 | 0.565 | 1.195 | 1.570 |
| 1,000 | CT ZIP | 299.75 | 0.771 | 1.376 | 1.787 |
| 3,600 | CT folder | 1,890.60 | 1.479 | 4.055 | 4.671 † |
| 3,600 | CT ZIP | 1,079.10 | 2.268 | 4.348 | 5.990 † |

A single image has no volume to reconstruct. † The 3,600-slice 3D view used a 2,048-slice preview on this Mac. All original slices were available in 2D. In 12 additional MPR pairs, the 3,600-slice folder took 3.509 s and ZIP took 4.350 s. The table retains the original six runs.

Opening an empty window took 1.623 s on first launch of a fresh app copy and 0.895 s on relaunch, measured separately. Results can vary with hardware and files. The published 2.13.0 packages predate this build. [All sizes, switching views, 3D drags, encodings and raw timings](docs/performance-39821751.en.md) · [Earlier screen observations and view changes](docs/performance.en.md)

## Architecture and Ecosystem

- **Native Desktop Workstation:** Built with Qt 6 / QML and local OpenGL rendering for low-latency viewing, interactive 3D reconstruction, and offline quantitative analysis.
- **Shared Imaging Kernel:** DICOM pixel codecs, geometry, PET quantification, MPR/CPR resampling, QA, and PACS modules are powered by the shared open-source kernel [Isotome](https://github.com/junforge-dev/isotome).
- **Companion Web & Mobile Viewer:** See [DicomVision](https://github.com/junforge-dev/DicomVisionClient) for the companion client/server workspace targeting browsers, Electron desktop, and iOS.

## Contributors and acknowledgments

Thank you to everyone who contributes to and supports VoxPlane.

<table>
<tr>
<td align="center">
  <a href="https://github.com/JennyTuan">
    <img src="https://avatars.githubusercontent.com/u/124764964?v=4&amp;s=128" width="64" height="64" alt="JennyTuan's GitHub avatar"><br>
    <strong>JennyTuan</strong>
  </a>
</td>
<td align="center">
  <a href="https://github.com/bjmvictor">
    <img src="https://avatars.githubusercontent.com/u/62158808?v=4&amp;s=128" width="64" height="64" alt="bjmvictor's GitHub avatar"><br>
    <strong>bjmvictor</strong>
  </a>
</td>
</tr>
</table>

## Features

| Area | Capabilities |
| --- | --- |
| Local images | Mixed file, folder, and ZIP / RAR / 7z / TAR archive selection, drag-and-drop, background import, DICOM tags, and a sidebar "Viewing" series badge. |
| PACS | DICOMweb query and download; supports traditional DICOM (DIMSE) connection tests, queries, and retrieval. |
| 2D and comparison | Windowing, inversion, color maps, playback, montage, custom viewports, and 2–4 series comparison with patient-space or relative-progress linking. |
| Reconstruction and 3D | Three-plane and oblique MPR, manual CPR (with path editing and CSV/PDF measurement reports), thick slabs, dual-series MPR comparison, volume rendering, presets, cropping, CT bed removal, and multi-phase CT 4D. |
| PET/CT fusion | Linked CT, PET, fused, and MIP views; SUV/source units, manual rigid registration, blending, and fused 3D. |
| Measurement and annotation | Length, angle, curve, rectangle, ellipse, and free-shape ROIs; text and arrows, list management, copy/paste, undo/redo, `Esc` to exit idle drawing tools, and confirmation before `Q` full reset. |
| Segmentation and VOI | CT/PET thresholding and spherical/ellipsoidal VOIs; CT/MR/PET mask management, directed 2D→MPR segment import, paint/erase, 1-pixel contrast outline backing in Fill + outline mode, connected-region editing, and statistics. |
| Local AI | TotalSegmentator CT multi-organ and renal cyst segmentation (3 mm fast model), MONAI lung nodule candidate detection, and PyRadiomics 14-feature CT lesion radiomics (standalone opt-out toggle); resumable byte-range downloads with PyPI mirror fallback, bottom status bar cancel, and offline local inference. |
| Analysis and export | CT water phantom QA/circular ROIs, point-source MTF, ramp FWHM and slice thickness; PNG, DICOM (preserving `StackID`/`ConvolutionKernel` when anonymized), unified-scope CSV/PDF, SEG/SR, and NRRD. |
| Workspaces and preferences | Tabs, detached windows, create/save/recover, retained results from closed tabs, themes, full zh-CN / en-US / pt-BR localization, input/display settings, and an offline manual. Supports toolbar ordering, active indicators inside "More", preset favorites, and reading-area maximization. |

## From reading images to CT batch statistics

Version 2.13.0 brings together three [roadmap milestones](docs/roadmap.md). To view images, drop a folder or ZIP into the window and double-click a series. Open **Results** on the right of the tab bar when you want to collect measurements.

1. **Set your reading preferences.** Press **⌘,** or **Ctrl+,** to open [Settings](docs/display-settings.md). Search for window width, PET, privacy or decimal places. A manual color map stays in place until you choose to follow defaults. Resetting window presets preserves custom entries.
2. **Find previous results.** Select **Workspace including closed tabs** and use **Locate** to check the original image. Click a row to select it. **⌘A / Ctrl+A** selects eligible results matching the current filters. Preview a PDF for one patient or export a [research CSV](docs/workspace-results-v1.md) across patients.
3. **Summarize CT regions.** Review the masks and VOIs. Use **Select CT regions** in a mixed list and open **CT batch**. Check the counts and sample row, choose a folder and click **Run statistics**. You can also import the [sample manifest](docs/examples/ct-batch/manifest.csv) from the sidebar.

| [Workspace results](docs/workspaces.md#工作区结果) | [CT batch and recovery](docs/ct-batch.md) |
| --- | --- |
| ![Selecting CT regions](docs/screenshots/2.13/results-en-US.png) | ![Sample table before running](docs/screenshots/2.13/batch-en-US.png) |

Basic statistics need no model. The 14 radiomics features are optional. Starting a batch from the workspace stores CT and mask copies and a local lookup table. Study codes can be linked back locally. Treat the exports as sensitive data. [Follow the steps](https://junforge-dev.github.io/voxplane/en/workspace.html#step-10)

## Display and export presets

Configure **initial display, screenshots, and reports** with live previews. Source window values are the default, and templates show exact WW / WL values. Review screenshot size, overlays, and privacy before saving the actual output. Configure report paper, orientation, content, and attribution with enlarged page previews. Presets apply to subsequent operations without overwriting current viewports.

![Report presets and enlarged page preview](docs/screenshots/en/76-report-presets-voxplane-2.7.0.png)

## From PACS query to viewing

Manage multiple PACS connections in **Settings → Sources**, search by patient, accession number, modality, or date, then select series to import in the background and open in 2D. Continue into MPR, 3D, or Tag views. Imports provide progress, cancellation, and duplicate-series merging; results enter the workspace only after complete validation.

- **DICOMweb:** QIDO-RS queries and WADO-RS downloads, with no authentication, Basic, or Bearer.
- **Traditional DICOM (DIMSE):** C-ECHO testing, Study Root C-FIND queries, C-MOVE retrieval, and a temporary C-STORE receiver during import. Configure the PACS address and remote AE, local receiving AE, listening IPv4 address, and port; register a reachable destination on the PACS as well.

[![Traditional DICOM configuration, query, and series import](docs/screenshots/en/52-dimse-import-voxplane-2.6.0.gif)](docs/screenshots/en/51-dimse-settings-voxplane-2.6.0.png)

Native UI demonstration using a real local DIMSE service and synthetic DICOM data. C-ECHO verifies connectivity; query permissions and the return path require an actual series import. Current DIMSE support excludes C-GET, DICOM TLS, upload, and a permanent receiver. See [PACS configuration](docs/pacs.md) and [integration scope](docs/validation/dicom-dimse.md).

## Local AI segmentation · TotalSegmentator

Go from CT viewing to editable organ segmentation in the same workspace (applies only to regular orthogonal, HU-calibrated CT volumes—not MR, PET, 2D, non-HU, or invalid-padding images):

- **Choose structures**: Search and select supported organs in CT MPR / 4D, with liver, spleen, and both kidneys selected by default.
- **Offline inference with global cancel**: Connect an existing or app-managed TotalSegmentator environment to process the current phase locally offline while images stay on your machine. Managed installs run on CPU / Apple MPS (Windows x64, macOS 14+ Apple Silicon; 10 GiB free space; CUDA also supported via custom external environments in Advanced). Package setup retries via the Tsinghua PyPI mirror when needed, large weights support SHA-256 verification and byte-range resumption on slow networks, and running tasks can be stopped from **Cancel task** in the bottom global status bar.
- **Keep editing**: Review overlays in three planes, refine with paint/erase and 1-pixel inner contrast outline backing in **Fill + outline** mode, toggle visibility, undo, and save a workspace or export SEG / NRRD (automatic results are for research and review and require user verification).

| Settings → AI Environment & Models | Live CT Multi-Organ Segmentation (TotalSegmentator Reference CT) |
| --- | --- |
| [![Settings → AI environment and models](docs/screenshots/2.13/ai-settings-en-US.png)](docs/screenshots/2.13/ai-settings-en-US.png) | [![CT multi-organ segmentation demo](docs/screenshots/local-ai/en-US/organ-segmentation.gif)](docs/screenshots/local-ai/en-US/organ-segmentation.png) |

In **Settings → AI**, enable local AI and click **Install** next to **CT organ and lesion segmentation**. Organ segmentation and kidney cyst analysis share one TotalSegmentator (3 mm fast) installation: compatible environments are reused, missing models are added on demand, and fresh installs isolate dependencies in an app-specific environment. Multi-organ demo imagery uses Jakob Wasserthal et al., [TotalSegmentator reference CT](https://github.com/wasserth/TotalSegmentator/blob/master/tests/reference_files/example_ct.nii.gz) ([TotalSegmentator license](https://github.com/wasserth/TotalSegmentator#license)).

<details>
<summary>Synthetic phantom workflow demo (selection, failure retry, and import)</summary>

[![VoxPlane automatic segmentation workflow: synthetic phantom selection, failure, retry and successful import](docs/screenshots/en/49-ai-workflow-voxplane-2.6.0.gif)](docs/screenshots/en/48-ai-complete-voxplane-2.6.0.png)

Recorded in the current application using a synthetic phantom and simulated inference output to demonstrate selection, failure, retry and successful import; this does not indicate model accuracy or runtime. To select an environment manually, open a CT and go to **MPR / 4D → Segmentation → Automatic segmentation → Advanced**.

</details>

[Setup and workflow guide](https://junforge-dev.github.io/voxplane/en/segmentation.html) · [TotalSegmentator project](https://github.com/wasserth/TotalSegmentator)

## CT lesion analysis and radiomics

1. **Setup, platforms, and opt-in gate**: In the CT sidebar **CT AI analysis** or **Settings → AI → CT automatic analysis**, enable local AI and install **CT organ and lesion segmentation** (TotalSegmentator, 10 GiB, CPU / Apple MPS) or **CT lesion candidate detection** (MONAI `lung_nodule_ct_detection`, 4 GiB, CPU—CUDA supported where available, does not use Apple MPS; both require Windows x64 or macOS 14+ Apple Silicon). AI starts off and enabling it alone downloads nothing. Network access is used only during initial setup (package downloads fall back to the Tsinghua PyPI mirror; weights use SHA-256 checks and byte-range resumption on slow connections); all inference runs offline locally and images never leave your machine. **Lesion radiomics** (PyRadiomics, 2 GiB, CPU) lives in its own section in **Settings → AI**, also supports **macOS 11+ Intel Macs**, and works even when local AI is switched off.
2. **Lung nodules vs. renal cysts (distinct outputs)**: Open a regular orthogonal, HU-calibrated CT in MPR or 4D without conflicting grayscale padding (ineligible volumes show clear notices; MR, PET, and plain 2D are excluded). Run lung nodules, renal cysts, or both sequentially:
   - **Lung nodule candidates (MONAI)**: Outputs **3D candidate bounding boxes and confidence scores** (no automatic segmentation mask), with locate, hide-box, and `Pending / Accepted / Dismissed` review states. To run radiomics on a nodule, click **Edit lesion** (including a 3D spherical brush) or import a 3D mask first.
   - **Renal cyst candidates (TotalSegmentator)**: Directly outputs **editable 3D candidate masks** with per-lesion review states.
3. **Review across planes & cancel**: Click a candidate to jump across all three planes, review status, and edit masks; use **Cancel task** in the bottom global status bar to stop slow downloads or inference, or use **Fill + outline** display mode for high-contrast 1-pixel inner boundaries. Switch between saved runs in the sidebar; saving the workspace preserves runs, masks, and review decisions (automatic outputs require human review and verification).
4. **Lesion radiomics (PyRadiomics `CT-native-25HU-v1`)**: In **Lesion radiomics**, confirm an orthogonal native-grid 3D mask spanning **at least 2 voxels along every axis (slice × row × column)** (single-slice 2D ROIs are excluded). Using fixed preset `CT-native-25HU-v1` (native voxels without resampling, **25 HU** bin width, max 512 bins, GLCM distance **1 voxel**), VoxPlane extracts **14 features** offline: 4 Shape (`VoxelVolume`, `MeshVolume`, `SurfaceArea`, `Sphericity`), 8 First-order (`Minimum`, `10Percentile`, `Mean`, `Median`, `90Percentile`, `Maximum`, `Variance`, `Entropy`), and 2 GLCM texture (`Contrast`, `JointEnergy`). Exported CSV includes engine versions, preset parameters, spacing, and limitations; manual, imported, or 2D→MPR directed masks work even with local AI switched off, and editing a mask flags previous reports stale until recalculated.

| Lung Nodule Detection (MONAI) | Lesion Radiomics (PyRadiomics 14 Features) |
| --- | --- |
| [![MONAI lung nodule detection demo](docs/screenshots/local-ai/en-US/lung-nodule.gif)](docs/screenshots/local-ai/en-US/lung-nodule.png) | [![PyRadiomics lesion radiomics demo](docs/screenshots/local-ai/en-US/lung-radiomics.gif)](docs/screenshots/local-ai/en-US/lung-radiomics.png) |

Lung nodule and radiomics demo imagery uses public datasets Armato SG III et al., [LIDC-IDRI](https://doi.org/10.7937/K9/TCIA.2015.LO9QL9SX) (TCIA, 2015) and Fedorov A et al., [DICOM-LIDC-IDRI-Nodules](https://doi.org/10.7937/TCIA.2018.H7UMFURQ) (TCIA, 2018) ([CC BY 3.0](https://creativecommons.org/licenses/by/3.0/)).

[MONAI lung nodule detector](https://huggingface.co/MONAI/lung_nodule_ct_detection) · [PyRadiomics](https://pyradiomics.readthedocs.io/)

## 2D viewing and comparison

Switch each viewport between original slices and axial/coronal/sagittal reconstructions, retaining its position and display state. CT/MR support windowing and inversion; PET uses quantitative display ranges. Drag series into layouts, create grids up to 6 × 6, or double-click to enlarge a viewport.

**Overlays and canvas:** corner information follows the global visibility setting until a viewport overrides it; restore inheritance in Viewport settings. This also controls the 2D plane selector. **Square viewport** resizes the application window for the current 2D canvas and turns off when manual window or sidebar resizing changes its shape.

**Pinch zoom** works across image views without changing tools, anchored at the finger midpoint on touchscreens or the pointer on trackpads. The sidebar tree and thumbnails mark the active series with a **Viewing** badge, and active tools tucked inside **More** stay highlighted. With a series selected, **D / X / T / Y** open 2D / MPR / 3D / CPR; context menus show available shortcuts. **A** opens annotations and **E** export. Active tool menus, text fields, and dialogs take priority. Pressing **Esc** exits idle drawing tools back to browsing, and pressing **Q** opens a confirmation dialog before clearing the current view and its corresponding measurements and annotations; save results first.

[![Series context menu and view shortcuts](docs/screenshots/en/65-view-shortcuts-voxplane-2.6.0.png)](https://junforge-dev.github.io/voxplane/en/workspace.html#step-6)

**Compare 2–4 series** with separate switches for scrolling, windowing, zoom, and other display operations. Re-enabling a sync option uses the selected viewport as its source. Compatible patient spaces support position linking, reference lines, and Alt-click location; relative-progress mode compares series with different slice counts. MR defaults to independent windowing and inversion. Neither linking mode performs automatic registration.

<table>
<tr>
<td width="50%"><b>MR viewing</b><br><a href="docs/screenshots/07-mr-reading-voxplane-2.6.0.png"><img src="docs/screenshots/07-mr-reading-voxplane-2.6.0.png" alt="MR viewing" width="100%"></a></td>
<td width="50%"><b>Custom 2D layout</b><br><a href="docs/screenshots/10-2d-layout-voxplane-2.6.0.png"><img src="docs/screenshots/10-2d-layout-voxplane-2.6.0.png" alt="Custom 2D layout" width="100%"></a></td>
</tr>
</table>

### Identify images, favorite presets, and focus on viewing

Tabs prioritize the original series description on the first line, with patient and available study information below. Missing fields are omitted; hover for full source details. Identity-hiding settings also cover the new reading labels. Window values consistently use **WW → WL**. Star CT presets to place favorites first; starring does not apply window values, and the preset list scrolls independently.

![CT preset favorites and the independently scrolling list](docs/screenshots/en/55-window-favorites-voxplane-2.6.0.png)

Click **Maximize image area** at the end of the tab bar, or press **F12** (Fn+F12 on some Mac keyboards), to hide both side panels and button rails. Repeat to restore their widths and expanded states. This affects only the current window and is independent of single-viewport enlargement and system full screen.

![Maximize and restore the reading area](docs/screenshots/en/54-focus-view-voxplane-2.6.0.gif)

## MPR, CPR, 3D, and 4D

- **MPR:** linked axial, coronal, and sagittal planes, oblique reconstruction, seven layouts, and MIP / MinIP / Mean / Sum thick slabs; four-up layouts add 3D spatial references and linked rotation.
- **CPR** opens from a CT or MR series context menu or MPR **More → CPR**. Draw multiple 3D paths, edit control points, and undo edits. Finishing a path keeps the reference planes visible. Press `V` to switch to the curved image and cross-section, `J` / `K` to step along the centerline, or `S` / `E` to mark an interval. Choose thin, maximum, or mean projection and display the sampling width and slab thickness. Measure on the reference planes or cross-section, select a saved measurement to revisit its original plane, and export CPR **CSV/PDF measurement reports**. Save paths and measurements in a workspace or export the curved image, cross-section, or layout as an anonymous PNG.
- **3D:** CT, MR, and PET volume rendering with presets, windowing, orientation, rotation, and region cropping; 20 CT presets and CT bed removal.
- **4D:** synchronized multi-phase CT playback, with segmentation and VOI stored by phase; separate slice playback within the current phase. The image and exported PNG identify the displayed phase.

![CPR: reference planes, curved image, and perpendicular cross-section](docs/screenshots/en/61-cpr-reference-voxplane-2.6.0.png)

**Dual-series MPR comparison** keeps position, rotation, CT windowing, and physical display-scale switches visible. Groups start independently. Enabling window/scale sync uses the selected group; position/rotation linking preserves existing offsets and synchronizes subsequent changes. Double-click to enlarge corresponding planes side by side. Linking does not perform automatic registration.

**MPR layouts:** switch between three-plane and 3D arrangements, maximize a viewport, and remember the layout.

![MPR four-up view and layout switching](docs/screenshots/11-mpr-layouts-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>Oblique MPR</b><br><a href="docs/screenshots/14-oblique-mpr-voxplane-2.6.0.png"><img src="docs/screenshots/14-oblique-mpr-voxplane-2.6.0.png" alt="Rotated oblique planes" width="100%"></a></td>
<td width="50%"><b>Dual-series MPR</b><br><a href="docs/screenshots/09-mpr-compare-voxplane-2.6.0.png"><img src="docs/screenshots/09-mpr-compare-voxplane-2.6.0.png" alt="Linked three-plane comparison" width="100%"></a></td>
</tr>
</table>

**3D presets and rotation**

![CT volume presets and rotation](docs/screenshots/04-volume-presets-voxplane-2.6.0.gif)

**4D playback**

![Synchronized multi-phase CT playback](docs/screenshots/03-4d-playback-voxplane-2.6.0.gif)

## PET/CT fusion

View CT, PET, fused planes, and whole-volume MIP together. Adjust orientation, color maps, and blending; perform manual rigid registration. PET provides SUV or source activity units when metadata allows, with VOI/threshold statistics computed from quantitative source data in the slice views. Fused 3D has separate CT and PET display controls.

![PET/CT plane and blend controls](docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>2D fusion</b><br><a href="docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png"><img src="docs/screenshots/05-pet-ct-fusion-voxplane-2.6.0.png" alt="CT, PET, fused, and MIP views" width="100%"></a></td>
<td width="50%"><b>3D fusion</b><br><a href="docs/screenshots/06-fusion-3d-voxplane-2.6.0.png"><img src="docs/screenshots/06-fusion-3d-voxplane-2.6.0.png" alt="CT anatomy and PET signal in 3D" width="100%"></a></td>
</tr>
</table>

## Measurement, segmentation, and reporting

- **Measurements and annotations:** length, angle, curve, rectangle, ellipse, and free-shape ROIs, with area, perimeter, and intensity statistics; text/arrows, list navigation, renaming, visibility, locking, copy/paste, undo/redo, and `Esc` to exit idle drawing tools.
- **Segmentation and VOI:** CT/PET thresholding and spherical/ellipsoidal VOIs; CT/MR/PET masks support paint/erase and keep/remove connected regions. Support directed 2D→MPR segment import, converting free-shape ROIs to single-slice segments, adjusting outline/fill (including 1-pixel inner contrast boundary backing in **Fill + outline** mode) and opacity, managing regions, undo and redo.
- **Results:** export unified-scope measurements as CSV/PDF or DICOM SR, with matching reference images in PDFs; exchange segments through DICOM SEG (recording `AUTOMATIC` algorithm metadata and guiding users when `FrameOfReferenceUID` is missing) or NRRD / Slicer, preserving overlap, names, and colors.

**Free-shape measurement.** Click to place at least three control points, then press Enter or double-click to close the contour and view its statistics. Double-clicking finishes at the last point placed.

Copy and paste completed measurements or annotations with **⌘C / ⌘V (Windows: Ctrl+C / Ctrl+V)**, including when a toolbar button has focus. Text fields and dialogs take priority; pasted statistics use the current viewport. QA circles do not use these clipboard shortcuts.

Copy a rectangle, ellipse, or freehand ROI, then choose Paste ROI in place on another original 2D slice of the same series and phase to keep the contour and measure the target pixels. Use ⇧⌘V on macOS or Ctrl+Shift+V on Windows.

[ROI statistics on the target slice](docs/screenshots/en/roi-in-place-2.8.0.png) · [Frame review before export](docs/screenshots/en/export-frames-2.8.0.png)

Unselected ROIs use compact labels and expand their statistics when selected. Metrics wait for enough valid points. Partly out-of-image ROIs use valid pixels for intensity statistics while retaining their full drawn area and dimensions.

![Measurement tools and grouped results](docs/screenshots/en/63-measurement-voxplane-2.6.0.png)

**Curve measurement.** Click at least three control points, then press Enter or double-click to measure the physical arc length of the smooth path.

![Curve measurement and control points](docs/screenshots/33-curve-measurement-voxplane-2.6.0.gif)

**Segmentation refinement:** paint and erase with millimeter or view-relative diameters, on the current slice or with a 3D spherical brush.

![MR segmentation painting, erasing, undo and redo](docs/screenshots/38-segmentation-refinement-voxplane-2.6.0.gif)

<table>
<tr>
<td width="50%"><b>Associated results import</b><br><a href="docs/screenshots/33-associated-import-voxplane-2.6.0.png"><img src="docs/screenshots/33-associated-import-voxplane-2.6.0.png" alt="Import SEG / NRRD associated with the current image" width="100%"></a></td>
<td width="50%"><b>Segmentation and report export</b><br><a href="docs/screenshots/32-structured-report-voxplane-2.6.0.png"><img src="docs/screenshots/32-structured-report-voxplane-2.6.0.png" alt="SEG, SR and NRRD export controls" width="100%"></a></td>
</tr>
</table>

### CT quality analysis

- **QA:** separate CT number/uniformity, water-noise, and external-air groups. Move circles, resize with four handles, delete, undo, and redo; diameter limits follow the remaining geometry. Calculate automatically on release, or retry with **Calculate**. Only applicable metrics appear, and historical records are not recalculated automatically. Export PDFs include images and tables, distinct water/air titles, and an optional software name configured in Export settings.
- **MTF / FWHM:** rectangular point-source selections, automatically determined sampling regions with visible bounds, and 110% adaptive integration for routine MTF calculations; independent ramp-line FWHM and slice-thickness analysis. Workspaces retain results, ROIs, and parameters; historical results change only when explicitly recalculated.

<table>
<tr>
<td width="50%"><b>CT water phantom QA</b><br><a href="docs/screenshots/en/68-water-qa-voxplane-2.6.0.png"><img src="docs/screenshots/en/68-water-qa-voxplane-2.6.0.png" alt="CT number, noise, and uniformity" width="100%"></a></td>
<td width="50%"><b>Point-source MTF</b><br><a href="docs/screenshots/en/67-mtf-analysis-voxplane-2.6.0.png"><img src="docs/screenshots/en/67-mtf-analysis-voxplane-2.6.0.png" alt="Independent MTF curve and spatial resolution analysis" width="100%"></a></td>
</tr>
</table>

## Data and workspaces

Import source DICOM images on the left and associated SEG / NRRD masks through **Import results** on the right (provides clear guidance if `FrameOfReferenceUID` is missing). Export source series as PNG or DICOM (anonymized DICOM preserves `StackID` and `ConvolutionKernel` to retain stack structure and kernel metadata), or save the current view as a PNG screenshot. Report dialogs use a unified export scope; see [export details](docs/export.md) for series export vs. viewport screenshot behavior. Before exporting, review frames for burned-in text and compare the selected frame count with the actual output count.

Drag tabs into detached windows or move them between windows. Workspaces preserve image references, layouts, measurements, segmentation masks, analysis results, selected tools, and refinement settings, with automatic recovery. Opening a series activates an existing tab of the same view type and preserves its reading state, or creates a tab if none matches. If you close a tab accidentally, choose **Reopen closed tab** from the tab-bar context menu, or press Ctrl+Shift+T / ⇧⌘T. The session remembers the last 20 closed, fully loaded reading tabs without edits. Workspace files retain completed editing results from closed tabs. Exiting prompts to save workspace changes. Keep source files available: workspaces store references and results, not source pixels, unfinished drafts, or undo history. Choose a fixed theme or follow the system appearance. Use local JSON language packs and window presets, an offline manual, feedback, and optional startup update checks.

Press **F1** to open the built-in guide. Search steps, shortcuts and zoomable images offline. **Watch demo online** opens the corresponding step in your browser. For offline animations, [download the bilingual manual](https://junforge-dev.github.io/voxplane/VoxPlane-manual.zip), unzip it and open `index.html`.

![Built-in guide and online demo link](docs/screenshots/2.13/manual-en-US.png)

<table>
<tr>
<td width="50%"><b>Imported workspace</b><br><a href="docs/screenshots/en/69-workspace-home-voxplane-2.6.0.png"><img src="docs/screenshots/en/69-workspace-home-voxplane-2.6.0.png" alt="Open selected series or import more images" width="100%"></a></td>
<td width="50%"><b>PACS browser</b><br><a href="docs/screenshots/16-pacs-browser-voxplane-2.6.0.png"><img src="docs/screenshots/16-pacs-browser-voxplane-2.6.0.png" alt="PACS study query and series download" width="100%"></a></td>
</tr>
<tr>
<td><b>Detached window</b><br><a href="docs/screenshots/13-detached-tabs-voxplane-2.6.0.png"><img src="docs/screenshots/13-detached-tabs-voxplane-2.6.0.png" alt="Detach a tab into another window" width="100%"></a></td>
<td><b>Workspace recovery</b><br><a href="docs/screenshots/en/72-workspace-voxplane-2.6.0.png"><img src="docs/screenshots/en/72-workspace-voxplane-2.6.0.png" alt="Create, open, and save a workspace" width="100%"></a></td>
</tr>
</table>

The image-source dialog separates **Favorite folders** and **Recent** on the left from file browsing on the right. The star beside the path saves a folder. Click a recent record to open it, clear the selected row, or choose **Clear all**; source files and favorites remain intact. The **⋯** beside Favorites manages names, paths, and ordering, with changes retained after restart.

![Quick access to favorite folders](docs/screenshots/en/66-image-sources-voxplane-2.6.0.png)

### Review external documents

Open a single-frame source series in 2D, then choose **Import results → Open SR / GSPS**. Navigate between supported measurements or annotations to check each on its original slice. The cyan overlay is temporary. It is excluded from saved workspaces and reports.

CSV and PDF now include recorded MTF50 and MTF10 in both image directions, the method and quality warnings. Reports use lp/mm regardless of the chart unit. Keep the source images available for verification when exporting MTF and FWHM. Recalculate older results that lack a pixel fingerprint.

[![Review SR measurements on a synthetic phantom](docs/screenshots/2.10/sr-en-US.png)](docs/screenshots/2.10/sr-en-US.png)

[See the GSPS overlay example](docs/screenshots/2.10/gsps-en-US.png)

## Appearance and controls

Choose **Follow system** in **Settings → Theme & language** to follow the operating system’s light or dark appearance. You can also select a fixed dark, neutral gray, or light theme. Neutral gray combines graphite panels with restrained cyan accents. Theme changes apply immediately and persist after restart; image windowing and color maps remain independent.

![MR viewing in the neutral gray theme](docs/screenshots/2.13/reader-graphite-en-US.png)

[Dark theme](docs/screenshots/2.13/reader-dark-en-US.png) · [Light theme](docs/screenshots/2.13/reader-light-en-US.png)

Adjust interface size, mouse bindings, wheel direction, and tool shortcuts in Settings. Button labels show the current shortcuts. Number keys select items in supported menus. Conflicting or reserved shortcuts are rejected. Edit corner information directly with sample values, drag within or between corners, and add or remove fields; changes save on release. Crosshairs, scales, measurement styles, and ROI metrics remain configurable. Chinese, English, and Brazilian Portuguese are built in, with support for additional local JSON language packs. Independent switches show labels for sidebar actions and right-side tools. Privacy options control identity overlays in new views and let you clear recent workspace entries.

![Appearance, language and button labels](docs/screenshots/2.13/settings-en-US.png)

![Direct corner editing and moves between corners](docs/screenshots/en/58-corner-editor-voxplane-2.6.0.gif)

[Mouse bindings and tool shortcuts](docs/screenshots/2.13/input-en-US.png)

### Arrange tools for each viewing task

In **Settings → Toolbars**, arrange left-side view shortcuts and right-side **Common / More** tools. Choose from six categories: **2D reading, MPR reconstruction, 3D, Montage, 4D, and Fusion**. Expand the detailed options to configure single-series/comparison modes and image types separately.

Drag icon tiles to reorder or move between groups, or select a tile and use move/transfer controls. Common tools are limited to seven. Changes remain a draft until **Save** applies them to all windows and persists them; **Cancel** discards the draft, and **Restore current default** affects only the current configuration. File, PACS, and bottom system entries stay fixed.

![Choose a view category, drag tools between Common and More, and save](docs/screenshots/en/53-toolbar-customization-voxplane-2.6.0.gif)

Published packages support verified downloads and in-app updates. Update prompts show a concise summary in the selected interface language, with access to full release notes. [Update settings](docs/screenshots/en/43-update-settings-voxplane-2.6.0.png)

[Series export completion](docs/screenshots/en/46-export-complete-voxplane-2.6.0.png) · [Automatic segmentation retry](docs/screenshots/en/47-ai-error-voxplane-2.6.0.png)

[View the interface gallery](docs/screenshots/README.md)

## Supported formats and limits

- Supports conventional CT/MR, classic static/whole-body PET, Enhanced CT/MR, and RLE, JPEG, JPEG-LS, and JPEG 2000 pixel decoding. Development builds add [full-frame HTJ2K decoding](docs/compressed-dicom.md), including lossless RPCL. MPR/3D require regular spatial sampling; PET quantification depends on metadata. Enhanced CT phases are browsed as groups and are not currently connected to 4D playback. CT volumes without HU calibration or with conflicting grayscale padding display eligibility notices and prevent invalid radiomics or lesion calculations.
- Common RGB, YBR, and PALETTE COLOR DICOM support 2D viewing, montage, multi-frame playback, and PNG export. Physical measurements require valid pixel spacing; color MPR / 3D and HU analysis are unavailable.
- Full UI localization for Simplified Chinese (`zh-CN`), English (`en-US`), and Brazilian Portuguese (`pt-BR`).
- NRRD supports current-phase volume export and segmentation import/export on the matching source grid. Standalone NRRD image viewing and automatic resampling are unavailable.
- NIfTI, dynamic/gated/Enhanced PET, MR 4D, fMRI/DTI analysis, and importing SR or RTSTRUCT as editable objects are not currently supported.
- SEG/SR keep source identity and image references; PNG/plain DICOM anonymization options do not apply to them. Anonymized exports do not erase text burned into pixels.

## Documentation and running from source

[Online manual](https://junforge-dev.github.io/voxplane/en/) · [Image support](docs/image-support.md) · [Local import](docs/local-import.md) · [PACS](docs/pacs.md) · [PET and fusion](docs/pet-mpr-fusion.md) · [Segmentation and VOI](docs/mpr-segmentation-voi.md) · [Export](docs/export.md) · [Offline manual notes](docs/manual.md) · [Development and packaging](docs/packaging.md)

```bash
uv run voxplane
```
