# Validation record

Date: 2026-10-13. Development host: Windows x86-64, Python 3.10.11, Node 24.13.0.

- `python -m pytest backend/tests -q`: 31 passed. Existing import/security/imaging/measurement/reconstruction/cache tests plus rejected storage-location changes preserving the prior setting and mapped-drive rejection before filesystem I/O are verified. The mapped-drive test is Windows-specific.
- `npm run build`: TypeScript check and production Vite build pass. Local assets include decoder workers and five WASM codecs. Warnings about large chunks and Node-only codec branches remain; compressed image browser tests are still required.
- `npm run test:browser`: one end-to-end test passes using Playwright Chromium 134 with software fallback permitted. It exercises the original stack/measurement/export/codec workflow plus GPU projection switching, CPU MPR/MIP/MinIP/AIP, oblique pitch changes and PNG download. Visible pixel checks prevent a blank canvas from passing. External browser requests are intercepted and rejected; zero are attempted in this scenario. Renderer identity is recorded separately by native hardware smoke tests.
- `npm run api:types`: OpenAPI and TypeScript declarations generated from the actual API.
- `node tests/desktop/smoke.mjs`: Electron 44.7 development smoke passes for archive, DICOM stack, 3D volume, and renderer isolation. Temporary synthetic studies are used, not patient data.
- `scripts/build-backend.ps1`: PyInstaller Windows x64 onedir backend build completes. Packaged runtime verification is a separate gate.
- `node tests/desktop/smoke.mjs --packaged`: rebuilt packaged EXE smoke passes for archive, DICOM stack, volume and isolation with PATH restricted to Windows System32. It launches its bundled backend, not the development Python runtime.
- `scripts/licenses.mjs` and `scripts/python-licenses.py`: generate dependency declaration inventories. These are evidence for review, not a completed redistribution-license audit.
- `npm test`: complete local suite passes (backend tests, TypeScript/production build, browser workflow, Electron development smoke). Services release ports 3000 and 8000 after shutdown.
- `npm run package:win`: unsigned Windows x64 NSIS installer built successfully. Initial default resource-editing failed because the toolchain's archive needed symbolic-link privileges; development packaging disables that optional step. Artifact hashes are in windows-build.json. Clean-machine installer acceptance remains pending.
- `scripts/benchmark.py`: a synthetic 128×256×256 signed CT phantom (16.9 MB originals, 32 MiB float32 volume) imported in 0.946 s and reconstructed in 0.251 s on this host. Mean coronal extraction was 0.010 ms and full axial MIP 2.894 ms. These are backend CPU timings, not UI or GPU latency targets.

This record does not certify clinical use, compressed syntax coverage, all offline workflows, child-process egress, physical GPU performance, packaged installers, Windows 10/11 separately, or macOS. These gates remain open in FEATURES.md.

## Patient-space reconstruction and native graphics update

- Frontend analytic test verifies the oblique basis is orthonormal and centered in patient coordinates.
- The API exposes typed volume and reconstruction geometry through generated OpenAPI declarations.
- CPU reconstruction grids preserve calibrated aspect ratios. Projection samples outside the acquired volume are excluded, including from AIP averages.
- Native hardware smoke runs query the actual WebGL renderer: Intel Graphics D3D11 and NVIDIA GeForce RTX 5060 Laptop GPU D3D11. NVIDIA is selected with the process-local high-performance GPU switch. See graphics-windows.json and graphics-windows-discrete.json for recorded capabilities and limits.
- Native smoke now exercises oblique reconstruction and pitch changes in addition to stack, 3D rendering and renderer isolation. Hardware evidence covers one host and a synthetic five-slice phantom, not the full platform or performance matrix.

## Volume display and storage controls update

- Four frontend analytic tests pass, including rotated crop-plane origins/normals, arbitrary clipping-plane reversal, scalar-range validation, transfer-function opacity and the oblique basis.
- Browser tests verify opacity zero removes rendered image pixels, restoring opacity restores the image, cropping reduces the visible region, reset restores it, and reversing clipping moves the visible pixel centroid to the opposite side. Color/sampling controls and all six crop bounds combined with an oblique clipping plane are exercised without page errors or external browser requests.
- Storage settings are changed through the visible dialog before reopening the existing study. API tests verify an unwritable path, relative path, UNC path and simulated mapped drive cannot replace the previous storage setting.
- Native folder-picker IPC is tested by injecting a synthetic dialog result in the test process. This proves the isolated bridge and storage update, not manual Windows/macOS picker behavior or macOS folder permissions.
- Unavailable pointer tools are disabled in CPU reconstruction views; window fields and reconstruction controls remain available. Volume Pan/Zoom selections now bind their actual gestures instead of always rotating.
- A regression test caught vtk.js 36.4.1's fixed six-slot clipping shader: a seventh plane produced an incorrect full image. The viewer now uses vtk.js's supported shader-replacement API to expand the three clipping uniform arrays to seven slots. The final retained-side assertion waits for rendered frames and verifies that six crop faces plus the oblique clipping plane still remove the intended side. This workaround is tied to the pinned vtk.js release and must be revalidated on upgrades.
- Rebuilt packaged EXE smoke passes on Intel and NVIDIA RTX 5060 D3D11, including the native storage bridge and a retained-side pixel-centroid check with all six crop bounds plus the clipping plane enabled. Development runtimes are excluded from the app's PATH in these runs. Updated installer hashes are recorded in windows-build.json.

## Version 0.2: detection, Groq features and redesign

Date: 2026-12-24. Host: Windows 11 x86-64, NVIDIA GeForce RTX 5060 Laptop GPU (8 GB), 15 GB RAM. Backend: Python 3.10.11. Detection pack: Python 3.12, PyTorch 2.14.1 with CUDA 13.0.

### Detectors

Each detector was loaded and run on this host with its real weights. The input in this table was synthetic, so it shows speed and memory, not accuracy.

| Detector | Input | Time | Peak GPU memory |
|---|---|---|---|
| Organ map (runs first) | 130-slice synthetic chest CT | 4 s | included below |
| Lung nodules, segmentation | same | 7 s | 5814 MB |
| Lung nodules, second model | same | 9 s | 4676 MB |
| Pleural and pericardial effusion | same | 10 s | 2598 MB |
| Liver lesions | same | 46 s | 3450 MB |
| Bleeding in the brain | load test, chest-sized; a head is smaller | 147 s | 3228 MB |
| Kidney cysts | load test | under 1 s | 2581 MB |
| Liver lesions, MR | load test | 6 s | 2630 MB |
| Chest X-ray | load test | 3 s | 228 MB |

- The four chest and abdomen detectors together took 80 s. The first build of this version needed 133 s for the same scan, without looking at mirrored copies. The GPU was then busy 16% of the time on average, and is now busy 91% (22 W and 98 W). On the real scans below, where only the two nodule models ran, it was busy about 75% of the time; the rest went to starting up and loading.
- Models trained on mirrored scans (effusion, bleeding, liver) now see each scan in eight mirrored copies. That is common practice, but its benefit was not measured here.
- When little GPU memory is free, tiles become smaller. With 2.4 GB both nodule models finished in 30 s and found the same four nodules. On one patient's scan, 96% of the organ voxels stayed the same with the smaller tiles.
- The demo CT contains four artificial nodules of 20, 14, 10 and 8 mm. Both models find all four and nothing else. On the same scan the effusion detector marks two regions and the liver detector three that are not there. The phantom is not a realistic body.
- `scripts/check-engine.py` compares the engine with the libraries it replaces. Resampling matches SciPy, scikit-image and MONAI to 1e-5, four models give at least 99.98% of the same answers as nnU-Net itself, and boxes around spheres of 6 to 24 mm lie within 0.8 mm of the true centre.

### Accuracy on real scans: lung nodules only

**Test data.** 28 chest CTs from LNDb, collected at one hospital in Porto, Portugal, with 1 mm slices. One to three radiologists read each scan independently. LNDb: Pedrosa et al., [arXiv:1911.08434](https://arxiv.org/abs/1911.08434); files from [Zenodo record 8348419](https://zenodo.org/records/8348419). The scans may not be passed on or used commercially, so they are not in this repository.

**Method.** Every second scan served for choosing settings. The other 14 were set aside, and all settings were fixed before their results were looked at, with one exception: one of the 14 was also used to try out the measuring script. Both versions then ran as complete applications. A nodule counts if at least two radiologists called it one. It is found if the centre of a mark lies inside it, or within 3 mm of the centre of a smaller one. Places that only one reader marked are neither hits nor false alarms.

**Result on the 14 scans set aside, with 25 nodules:**

| Setting | Found, first build | Found, now | False alarms per scan, first build | Now |
|---|---|---|---|---|
| High | 20 (80%) | 23 (92%, interval 75 to 98%) | 8.4 | 10.8 |
| Balanced | 17 (68%) | 21 (84%, interval 65 to 94%) | 5.4 | 5.1 |
| Strict | 17 (68%) | 14 (56%, interval 37 to 73%) | 4.0 | 1.1 |

- Typical time per scan: 31 s, first build 84 s.
- The averages hide large differences. At the balanced setting the median is 2 false alarms per scan, but one scan has 31 and two have 9. Many of those spots look like tiny nodules that no reader listed. They are still counted as false alarms.
- The strict setting now means what it says: a quarter of the false alarms, but it also finds three nodules fewer than the first build did.
- Findings on which both models agree are more reliable: 10 nodules and 9 false alarms in the 14 scans. Alone they cover only 40% of the nodules.

**What was changed because of the scans used for choosing settings:**

- The two models' scores are now averaged, with weight 0.25 for the outline and 0.75 for the box. Before, the higher score counted, which ranked nodules worse than the box model alone.
- The box model looks at three magnifications. That did better than eight mirrored copies at one magnification in 97% of random redraws of the scans, and takes less than half the time. More looks brought nothing further.
- The outline model now works at the resolution it was trained at. Its authors' program shrinks the scan first, and then finds 13 instead of 16 of the 25 nodules in those scans.

**Limits of this test:**

- 25 nodules are few, as the intervals show. The gain over the first build is four nodules, so part of it could be chance.
- One hospital, 1 mm slices. Thick slices, other scanners and other patient groups were not tested.
- Half of all agreed nodules in LNDb measure 4 to 6 mm. Results for large nodules cannot be read from this.
- The box model was trained on LUNA16. The authors of the outline model name LIDC-IDRI as part of its 1,353 training scans and do not name the rest, so an overlap with LNDb cannot be ruled out.
- **No other detector was measured on patients**: effusion, bleeding, liver, kidney and chest X-ray findings have no accuracy figure.

To repeat it, unpack the scans from `data0.rar` (the test used the first 28) and run:

```powershell
.venv\Scripts\python.exe scripts\convert-lndb.py SCANS allNods.csv PREPARED --every 2 --start 1
.venv\Scripts\python.exe scripts\detect-eval.py PREPARED PREPARED\labels.csv --detectors nodule-seg,nodule-box
```

`scripts/detect-eval.py` also measures any detector on labelled scans of your own. LIDC-IDRI and LUNA16 are unsuitable, because both models were trained on them.

### Automated checks

- Backend: import, geometry, region measurement on analytic phantoms (size, volume, slice, position, rotated acquisitions), storage, ranking, upgrade of a 0.1 archive, out of memory, cancellation, missing weights, invalid output, a crashing worker, and a worker that ends with the application.
- Privacy, against a stand-in for Groq that records every byte: no request while Groq is off; no name, record number, date, identifier or key in any request; no picture without approval; the preview equals what is sent; covered areas are black in the outgoing picture. Removing the text scrubber, the covers or the approval check makes these tests fail.
- Browser: detect, jump, accept, reload and undo; the outgoing preview; copilot actions and refusals; command palette and keyboard. The outline is compared with the image pixels after rotation and flipping, in GPU and CPU mode. The earlier workflow test still passes. No request leaves this computer.
- Desktop: the development and the packaged application pass the smoke test, including access to the credential store and the detection panel. The packaged run has no development tools on its PATH.
- Appearance was checked at 1500 by 960 and at the minimum window size of 1000 by 650 with real detection results.

### Found and fixed

- Boxes from the second nodule model lay 2.5 to 6 mm off on each axis. The installed MONAI version places its reference boxes differently from the one the model was trained with.
- Large nodules found only by the second model were dropped, because the organ map does not count the inside of a large nodule as lung.
- When memory ran out, the failed attempt kept its share in use, so the lighter setting could fail as well.
- "Rotate 90°" had no effect in 0.1. Cornerstone ignores a rotation passed to `setCamera`.
- Outlines were half a pixel off in CPU mode, because that renderer counts from the corner of a pixel.
- A label could hide a neighbouring mark. It now moves below its own mark, or is left out.
- The copilot first used an open response stream. Kaspersky on this host holds back an HTTP response until it is complete, even on the loopback address, so the copilot and the viewer waited for each other. It now uses short complete responses.

### Not verified

- The real Groq service. A connection without a key reaches it and is refused as expected; no request with a key has been made.
- Detection on macOS, on AMD or Intel graphics, or on graphics cards with less than 8 GB. Little free memory was only simulated on the 8 GB card.
- The Windows installer on a clean machine.
