# Startup: install and run OMRFlow

Quick notes for getting OMRFlow running on a new computer. For full detail see
[`docs/DEVELOPMENT_GUIDE.md`](docs/DEVELOPMENT_GUIDE.md) and
[`docs/USER_GUIDE.md`](docs/USER_GUIDE.md).

## Requirements

- Windows 10/11 64-bit (Linux/macOS work from source; see the note in step 2).
- Python **3.12 or newer** — check with `python --version`.
- Git.
- A desktop session (the GUI needs a display).

## 0. Install Python and Git (if missing)

On Windows 10/11, `winget` (App Installer) can install both from PowerShell:

```powershell
winget install --id Python.Python.3.12 -e --source winget
winget install --id Git.Git -e --source winget
```

Then **close and reopen PowerShell** so the updated `PATH` is picked up, and
verify:

```powershell
python --version      # expect Python 3.12.x
git --version
```

- If `python` opens the Microsoft Store or is not found, use the Python
  launcher instead (`py -3.12 --version`, and `py -3.12 -m venv .venv` in
  step 2), or disable the `python.exe` / `python3.exe` App execution aliases
  under *Settings → Apps → Advanced app settings → App execution aliases*.
- Without `winget`, download the installer from
  <https://www.python.org/downloads/windows/> and tick
  *Add python.exe to PATH* during setup.

### LibreOffice (needed for PDF reports)

PDF export in step 9 (*Reports*) converts the generated workbook with
LibreOffice. XLSX reports work without it; *Generate PDF* does not.

```powershell
winget install --id TheDocumentFoundation.LibreOffice -e --source winget
```

OMRFlow looks for `soffice.exe` on `PATH` and in
`C:\Program Files\LibreOffice\program\`. Restart OMRFlow after installing.

The Python dependencies (PySide6, OpenCV, NumPy, pandas, openpyxl, …) are
installed by `pip` in step 2; nothing else needs installing by hand.

## 1. Get the code

```powershell
git clone https://github.com/sajidbuet/OMRFlow.git
cd OMRFlow
```

## 2. Create the virtual environment and install

Run these from the repository root (the folder containing `pyproject.toml`):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

- On Linux/macOS, activate with `source .venv/bin/activate` instead.
- `.[dev]` installs the app in editable mode plus pytest, pytest-qt, Ruff and
  mypy. Use `pip install -e .` if you only want to run the app.
- `.venv/` is git-ignored; each computer needs its own.

### Troubleshooting activation (PowerShell)

- **`The module '.venv' could not be loaded`** — the `.venv` folder does not
  exist in the current directory. `cd` to the repository root and re-run
  `python -m venv .venv`.
- **`running scripts is disabled on this system`** — allow local scripts for
  your user, then activate again:
  ```powershell
  Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
  ```
- Activation is optional: you can call the environment's Python directly,
  e.g. `.venv\Scripts\python.exe -m omr_scanner`.

## 3. Start the software

With the environment activated:

```powershell
python -m omr_scanner                 # from the source checkout
omrflow                               # console entry point (after install)
omrflow-gui                           # same, without a console window
omrflow "C:/exams/midterm"            # open a project on start-up
omrflow --log-level DEBUG             # verbose logging
```

Sample material for a first look: `Sample-Project/` and the example sheet
`examples/ECE-0000.png`.

## 4. Run the checks (optional)

```powershell
pytest                                # whole suite
pytest tests/unit                     # fast, no Qt
.\pytest-ruff-mypy.ps1                # tests + Ruff + mypy
```

## 5. Build the Windows executable (optional)

Needs PyInstaller (the `packaging` extra):

```powershell
pip install -e ".[packaging]"
.\scripts\release\Build-App.ps1 -Clean
.\dist\OMRFlow\OMRFlow.exe
```

To build the installer (`OMRFlow-<version>-Setup-x64.exe`, which installs to
`C:\Program Files\OMRFlow\`), install Inno Setup 6 first, then:

```powershell
winget install --id JRSoftware.InnoSetup
.\scripts\release\Build-Installer.ps1
```

See [`docs/release/RELEASE_CHECKLIST.md`](docs/release/RELEASE_CHECKLIST.md)
for the full release procedure.

## Using a published installer instead

Pre-built installers are on the
[GitHub Releases page](https://github.com/sajidbuet/OMRFlow/releases).
Note that a release can be older than `main`, and an older build may refuse a
project saved by a newer version.
