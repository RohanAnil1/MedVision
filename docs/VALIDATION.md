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

Each detector was loaded and run on this host with its real weights. Input was synthetic, so this shows that they work here, **not how accurate they are**.

| Detector | Input | Time | Peak GPU memory |
|---|---|---|---|
| Organ map (runs first) | 130-slice synthetic chest CT | about 40 s | included below |
| Lung nodules, segmentation | same | 34 to 41 s | 3146 MB |
| Lung nodules, second model | same | 9 to 13 s | 1801 MB |
| Pleural and pericardial effusion | same | 29 to 35 s | 1281 MB |
| Liver lesions | same | 40 to 45 s | 2016 MB |
| Bleeding in the brain | load test | 47 s | 1688 MB |
| Kidney cysts | load test | 25 s | 1370 MB |
| Liver lesions, MR | load test | 19 s | 1379 MB |
| Chest X-ray | load test | a few seconds | 228 MB |

- Both nodule models: 71 to 95 s in total including the organ map. All six chest and abdomen detectors: 170 s.
- The demo CT contains four artificial nodules of 20, 14, 10 and 8 mm. Both models found all four, measured as 21.3, 15.2, 11.0 and 7.9 mm, with no false nodule. `scripts/detect-eval.py` reports this as 4 of 4 with a 95% interval of 51% to 100%.
- On the same scan the effusion detector marked three regions and the liver detector one that are not there. The phantom is not a realistic body, so this says little about patients, but it shows that false alarms happen.
- The second nodule model and the chest X-ray model were also run on the processor. The X-ray scores were identical. The nodule model found the same four nodules and one duplicate with a low score.
- **Accuracy on patients has not been measured.** It needs labelled scans that the models were not trained on. LIDC-IDRI and LUNA16 are unsuitable, because both nodule models were trained on them.

### Automated checks

- Backend: import, geometry, region measurement on analytic phantoms (size, volume, slice, position, rotated acquisitions), storage, ranking, upgrade of a 0.1 archive, out of memory, cancellation, missing weights, invalid output, a crashing worker, and a worker that ends with the application.
- Privacy, against a stand-in for Groq that records every byte: no request while Groq is off; no name, record number, date, identifier or key in any request; no picture without approval; the preview equals what is sent; covered areas are black in the outgoing picture. Removing the text scrubber, the covers or the approval check makes these tests fail.
- Browser: detect, jump, accept, reload and undo; the outgoing preview; copilot actions and refusals; command palette and keyboard. The outline is compared with the image pixels after rotation and flipping, in GPU and CPU mode. The earlier workflow test still passes. No request leaves this computer.
- Desktop: the development and the packaged application pass the smoke test, including access to the credential store and the detection panel. The packaged run has no development tools on its PATH.
- Appearance was checked at 1500 by 960 and at the minimum window size of 1000 by 650 with real detection results.

### Found and fixed

- "Rotate 90°" had no effect in 0.1. Cornerstone ignores a rotation passed to `setCamera`.
- Outlines were half a pixel off in CPU mode, because that renderer counts from the corner of a pixel.
- The copilot first used an open response stream. Kaspersky on this host holds back an HTTP response until it is complete, even on the loopback address, so the copilot and the viewer waited for each other. It now uses short complete responses.

### Not verified

- The real Groq service. A connection without a key reaches it and is refused as expected; no request with a key has been made.
- Detection on macOS, on AMD or Intel graphics, or on graphics cards with less than 8 GB.
- The Windows installer on a clean machine.
