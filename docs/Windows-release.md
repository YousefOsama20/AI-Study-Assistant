# Windows 0.1.0 evaluation build

## Use a package

Windows 10 or 11 x64 with .NET Framework 4.8 or later is the target. These are unsigned local evaluation builds. Keep the library folder separate from the program files.

| File | How to use it |
| --- | --- |
| `Miftah-Portable.zip` | Extract the entire ZIP. Run `Miftah.exe` beside the `backend` folder. |
| `Miftah-Setup.exe` | Install for the current Windows account and open Miftah from Start. Close the app before upgrading. |
| `SHA256SUMS.txt` | Compare the two file hashes with `Get-FileHash -Algorithm SHA256` after copying. |

The default installation goes into `%LOCALAPPDATA%\Programs\AIStudyAssistant\app`. Both versions use `%LOCALAPPDATA%\AIStudyAssistant` for the library, OCR results, settings and logs. Uninstall through Windows Settings to remove the installed program and keep the library. Only one copy can open the same library at once. API keys protected by Windows must be set up again under a different account.

## Build from source

Use Windows PowerShell on an x64 build PC with .NET Framework 4.8, the Framework MSBuild compiler and the Python 3.10 x64 Agent Conda environment. From the repository root:

```powershell
conda activate Agent
.\build.ps1
```

Use `.\build.ps1 -PostgresTests` to include the server compatibility and migration tests. Those tests require a local PostgreSQL account with database creation privileges. They create disposable databases. The default build and the distributed desktop app work without PostgreSQL.

The script restores the Python tools in [requirements-build.txt](../src/requirements-build.txt), the Microsoft .NET Framework reference assemblies if needed and NSIS 3.11. The reference and NSIS archives are checked against pinned SHA-256 hashes. The build expects the existing x64 Tesseract 5.5.5 runtime under `src/runtime/tesseract` with English, Arabic and orientation data. Its file list and hashes are in [tesseract.sha256](../packaging/tesseract.sha256). Those third-party binaries are excluded from Git. To build on a second development machine, copy the verified runtime tree there first.

The build runs Python and WPF tests, freezes the backend with PyInstaller, includes migrations and templates, copies the approved OCR files, and creates a dependency inventory. It stages and tests the two packages in a temporary folder before replacing the outputs in `dist`. Intermediate files and downloaded build tools stay under `.build` and `desktop/.packages`. No GitHub upload or public release is performed.

## Local test results

The Miftah test run passed 31 Python tests with PostgreSQL enabled, plus the WPF integration suite. It exercised a synthetic PDF with the red equation `2x + 3 = 17`. The reader returned `2x+3=17`.

| Package | Verified locally |
| --- | --- |
| Extracted ZIP | WPF imported a mixed PDF, highlighted image OCR, displayed right-to-left text and opened a cited source. The AI test used a local simulated provider. |
| Installer | A silent install to a temporary path with Arabic characters and spaces ran without provider keys. After an interrupted import and reinstall of the same build, all eight pages finished. Search found native text on page 1 and OCR text on pages 2 and 8. Uninstall preserved the SQLite library. |

Temporary installs skip the default Start menu and Settings registration. To include a legacy upgrade in the release test, set `MIFTAH_UPGRADE_FIXTURE` to the full path of the earlier installer. The test installs both releases into one temporary directory and verifies the project and OCR preference after upgrade.

## Verify a clean machine

Copy the two packages, checksums and [Verify-Windows.ps1](../packaging/Verify-Windows.ps1) to a clean Windows test PC. Compare the checksums with the originals. Run the following in PowerShell, first for the extracted ZIP and then after installing.

```powershell
.\Verify-Windows.ps1 -AppFolder 'C:\Test\Portable'
.\Verify-Windows.ps1 -AppFolder "$env:LOCALAPPDATA\Programs\AIStudyAssistant\app"
```

The check starts a temporary library with no provider keys and a Windows-only executable search path. It generates a scanned PDF in memory, imports it, and searches for a number that only appears inside the image. It reports the OS version and test result. It does not require Python, Tesseract, Docker or a database server on the test PC.

On both Windows 10 and Windows 11 x64, also check the following manually.

1. Disconnect from the network and launch the app as a standard user. Open an English and Arabic PDF from a folder with spaces and Arabic characters.
2. Confirm that page previews, selectable text, extracted pictures, OCR highlights and keyword search work. Close the app during an import, reopen it, and confirm it resumes.
3. Install over a previous copy, open the app from Start, check the same library, uninstall through Settings and confirm that user documents remain available.
4. For an optional live-provider test, configure test keys and use a non-sensitive PDF. Check that an answer links to the right page. Providers receive text and may charge for usage.
5. Record the Windows edition, build, DPI, package hashes and results. For startup errors, check `%LOCALAPPDATA%\AIStudyAssistant\logs\backend.log` and redact personal details before sharing.

## Before public distribution

The repository's Apache license covers the project's code. Bundled dependencies have separate terms. The package includes an inventory and available license files in `notices`. The automatic inventory matches files to installed Python distributions, so it can list overlapping packages in a shared environment. It is not a full native DLL licensing audit.

- [PyMuPDF and MuPDF](https://pymupdf.readthedocs.io/en/latest/about.html#license-and-copyright) are offered under AGPLv3 or a commercial agreement. Confirm the applicable [Artifex licensing route](https://artifex.com/licensing/) and prepare the required source and notices before public distribution.
- [Tesseract](https://github.com/tesseract-ocr/tesseract) uses the Apache 2.0 license. Review the exact Windows binary distribution, language data and companion DLL notices separately.
- Check [PyInstaller's bundling exception](https://pyinstaller.org/en/stable/license.html), [NSIS licensing](https://nsis.sourceforge.io/License) and the native runtime redistribution rights. Preserve all required attributions and decide how to sign the final executables.
