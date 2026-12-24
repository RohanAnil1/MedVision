# MedVision

An independent DICOM workstation for education and research that finds possible abnormalities on your own computer. The original MyRadiologyHub portal is outside this application's repository and runtime.

**Not a medical device.** The detectors miss things and raise false alarms. An empty result means "no findings from these detectors", never "normal". Do not use MedVision for diagnosis or treatment.

**Development status:** local detection with dedicated medical models, an optional Groq copilot and second look, real DICOM import, local SQLite archiving, protected APIs, Cornerstone stack tools, backend MPR/projections/oblique resampling, and frontend GPU volume integration are implemented. Full feature parity and cross-platform qualification are not complete. See [feature status](docs/FEATURES.md).

## Development setup

Development downloads dependencies. Installed distributions must not download any components.

Windows PowerShell (Python 3.10+, Node 22.12+):

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
npm.cmd ci
npm.cmd run build
npm.cmd start
```

macOS (native Python and Node matching the build architecture):

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
npm ci
npm run build
npm start
```

The localhost launcher opens a temporary local launch page. Click **Open MedVision workstation** to create a browser session. The single-use launch credential travels in a POST body, never in a URL. Services listen only on `127.0.0.1:3000` and `127.0.0.1:8000`. Stop the launcher with Ctrl+C. `npm run desktop` launches Electron against the same built frontend and local backend.

Import a DICOM folder or files; then select a series in the archive. Stack tools use actual DICOM geometry and decoded pixels. Multiple viewports can show different series. MPR/3D require consistent spatial geometry; malformed, irregular and tilted series produce explicit errors. CPU stack mode is available; software 3D rendering is still pending.

Axial/coronal/sagittal views offer slice, MIP, MinIP and AIP selection. The CPU option also enables local patient-axis reconstructions with physical aspect ratio. Oblique views use local resampling with yaw, pitch and offset controls and PNG export. For rotated acquisitions, these views follow patient LPS coordinates rather than merely relabeling array axes. A bounded read-only volume cache avoids decoding an unchanged series for every interaction.

Windows selects its system graphics adapter by default. `MedVision.exe --force_high_performance_gpu` requests the discrete adapter; native smoke tests on the current host recorded Intel D3D11 and NVIDIA RTX 5060 D3D11 paths. This does not qualify other hardware or drivers.

In 3D mode, use Volume Display to change color preset, scalar threshold, opacity, lighting and sampling quality. Crop bounds follow the acquisition axes; the separate clipping plane uses patient-space yaw, pitch, offset and a reversible retained side. Reset restores the default display. Drag the view to rotate, or select Pan/Zoom for their primary mouse gestures.

Workstation Settings lets you select a new local study-storage folder. Desktop mode offers a native folder picker; localhost mode accepts an absolute path. New imports use the selected folder. Existing originals remain at their original locations and remain accessible through the same archive index.

The saved-measurements toolbar button opens persisted stack measurements and CSV/JSON/PDF export. Measurements are calculated locally against their source images; missing calibration uses pixel units. Annotation persistence on reconstructed planes remains pending.

The archive defaults to `%LOCALAPPDATA%/MedVision/` on Windows or `~/Library/Application Support/MedVision/` on macOS. `MEDVISION_DATA_DIR` overrides it for development/testing. Archive storage can be changed through the local settings API; existing studies stay where they were imported. Data is not uploaded. PACS remains disabled until its implementation and acceptance tests are complete.

## Detection

Detection runs entirely on your computer, on an NVIDIA GPU when there is one and on the processor otherwise. It is an optional pack with its own Python environment, so it cannot disturb the viewer. It needs Python 3.11 or 3.12 and about 7 GB of disk space:

```powershell
python scripts/setup-detection.py
```

The script downloads PyTorch, the detection libraries and the model weights, and checks every weight file against a recorded SHA-256. This is the only step that needs the internet. The detection process blocks all network connections except to this computer. `--check` verifies an existing pack without downloading anything. An installed MedVision looks for the pack in the `detection` folder of its data directory; pass that folder with `--home`.

| Scan | Finds | Model | Licence |
|---|---|---|---|
| Chest CT | Lung nodules | TotalSegmentator `lung_nodules` and the MONAI nodule detector, two independent opinions | Apache-2.0 |
| Chest CT | Pleural and pericardial effusion | TotalSegmentator `pleural_pericard_effusion` * | Apache-2.0 |
| Head CT | Bleeding in the brain | TotalSegmentator `cerebral_bleed` * | Apache-2.0 |
| Abdomen CT | Liver lesions, kidney cysts | TotalSegmentator `liver_lesions` *, `kidney_cysts` | Apache-2.0 |
| Abdomen MR | Liver lesions | TotalSegmentator `liver_lesions_mr` * | Apache-2.0 |
| Chest X-ray | 18 findings with scores and a heat map | TorchXRayVision | Apache-2.0 |

\* The authors trained these on small datasets and expect them to be less robust. The panel says so.

Open a series, choose **Findings** and **Run detection**. MedVision first maps the organs, then runs only the detectors that suit what it sees. Every finding gets a size, volume, mean density, location and slice, measured on this computer. Findings on which two models agree come first. Click one to jump to it, then accept, edit or reject it. Accepted findings are saved as measurements marked "AI-assisted".

**How accurate is it?** Only the lung nodule detection has been measured on patients. On 14 chest CTs that were set aside for the test, the balanced setting marked 21 of the 25 nodules that two radiologists agreed on (84%, 95% interval 65 to 94%). It also marked other spots: 2 in a typical scan, 5 on average, and 31 in the worst one. The scans come from one hospital, so expect other results elsewhere. No other detector has an accuracy figure. [docs/VALIDATION.md](docs/VALIDATION.md) has the method and the limits.

On an RTX 5060 Laptop GPU, checking a chest CT for nodules takes about 30 seconds.

To measure on your own labelled scans, see `python scripts/detect-eval.py --help`; `scripts/convert-lndb.py` prepares the public LNDb scans for it. `python scripts/make-demo-study.py FOLDER` creates a synthetic chest CT to try things out; it says nothing about accuracy on patients.

Fractures on CT, brain tumours, mammography and ultrasound are not covered.

## Groq (optional, off by default)

With your own [Groq](https://console.groq.com) key you can add:

- a **copilot** that operates the viewer from plain sentences and explains findings,
- a **second look**: a vision model judges each finding without being told what the detector reported. Its disagreement adds a flag and never hides a finding,
- a **quick or deep review** of the whole scan. Deep covers every slice. These observations are marked as low reliability.

Turn it on under **Workstation settings**. The key is kept in Windows Credential Manager or the macOS Keychain and never returned by the local API. `GROQ_API_KEY` works too.

What Groq receives: your messages, technical details such as slice numbers and measurements, and pictures drawn again from pixel values, without DICOM tags. Names, record numbers, dates and identifiers are removed from text. Before the first picture of a series is sent you see exactly what goes out, can cover written text, and must approve it. **Text burned into an image cannot be detected reliably, so look before you approve.** Settings lists every request. Groq may keep data for up to 30 days unless you turn on Zero Data Retention in its console.

The vision model (`qwen/qwen3.8-27b`) is a Groq preview and may be withdrawn. Another model can be chosen in the settings.

## Keyboard

Ctrl+K opens the command palette. Arrow keys, Page Up/Down, Home and End move through slices and Space plays them. W, P, Z, L, A, C, R, E and F pick tools, 1 to 4 pick a window preset, I inverts, and G switches between one and four viewports.

## Verification

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests -q
npm.cmd run build
npm.cmd test
npm.cmd run api:types
```

`npm test` runs everything: backend, privacy, unit, browser and desktop tests. The browser tests use scripted detectors and a stand-in for Groq on this computer, so they need neither the detection pack nor a key.

After changing the detection engine or its library versions, also run `.detection\venv\Scripts\python.exe scripts/check-engine.py`. It takes about 80 seconds on an NVIDIA GPU and compares the engine with the libraries it replaces: resampling, orientation, model input and output, and the position of detected boxes.

The imaging tests create synthetic CT data with known pixel values, geometry, and spacing. Browser tests exercise the production build and monitor outbound browser requests. Passing these tests alone does not qualify every GPU, Windows version, or macOS architecture.

## Desktop builds

Windows:

```powershell
.\scripts\build-backend.ps1
npm.cmd run package:win
```

macOS (run separately on ARM64 and Intel build hosts):

```sh
sh scripts/build-backend.sh
npm run package:mac
```

The macOS packaging script checks Python/Node architecture agreement, rebuilds the backend and frontend, and produces only the current host architecture's DMG. Run it on ARM64 and Intel hosts separately. Code signing and notarization require the publisher's credentials and are release gates. Native macOS builds remain unverified until their qualification records are recorded.

## Privacy and security

Without Groq, MedVision makes no outbound connections: no cloud services, telemetry, remote assets, mandatory updates, or online activation. With Groq turned on, only the local backend connects, and only to `api.groq.com`; the top bar shows **Groq on**. The backend requires a random launch secret, validates Host and Origin, and does not log HTTP access requests. Electron uses a sandboxed renderer, isolated preload, narrow export IPC, and blocks non-local renderer requests. DICOM is untrusted input; broader decoder isolation and resource-pressure testing remain pending.

## License

MIT for MedVision source. Bundled third-party packages have their own licenses; the inventories in `docs/` need a review before distributing installers. The detection pack is installed by you from its publishers and is not part of the installer. One of its libraries, `connected-components-3d`, is LGPL-3.0-or-later.
