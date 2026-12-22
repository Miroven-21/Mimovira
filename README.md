# Mimovira

Mimovira connects Live Link Face on your iPhone to VTube Studio on Windows. It maps ARKit expression coefficients and head rotation to the active model. The desktop app includes live input meters, calibration, eye and mouth controls, per-model profiles and a sleep motion for tracking loss.

**v0.1.0 · Public beta · Windows 10 or 11 (64-bit)**

## Download for Windows

[Download Setup (.exe)](https://github.com/Miroven-21/Mimovira/releases/download/v0.1.0/Mimovira-0.1.0-Setup-x64.exe) · [Download Portable (.zip)](https://github.com/Miroven-21/Mimovira/releases/download/v0.1.0/Mimovira-0.1.0-Portable-x64.zip) · [Release notes and checksums](https://github.com/Miroven-21/Mimovira/releases/tag/v0.1.0)

Both versions include Python. Choose **Setup** to install Mimovira for your Windows account. For **Portable**, extract the entire archive to a writable folder, keep the `_runtime` folder beside `Mimovira.exe`, and run the executable. These beta builds are unsigned. Windows may show a SmartScreen warning.

## Connect your iPhone

1. Open VTube Studio, load your model and enable plugin API access (default port 8001).
2. Open Mimovira from the Start menu or run `Mimovira.exe` in the portable folder.
3. Connect both devices to the same trusted private network. Choose **Copy IP** in Mimovira. If your PC has several adapters, use **Show** to pick the address on the iPhone's network.
4. In Live Link Face select Live Link (ARKit), enable Stream Head Rotation, add the PC address as a target on UDP 11111 and enable LIVE.
5. Click **Start tracking**, approve your phone and allow **Mimovira** by **Mimovira Project** in VTube Studio. Look straight ahead with your face relaxed and click **Calibrate**.

For the installed version, settings are in `%LOCALAPPDATA%\Programs\Mimovira\data`. The portable version stores them in `data` beside the executable. Keep this folder private.

## Running from source

Install Python 3.11 or 3.12 with the Python Launcher, pip and Tcl/Tk. Extract the source into a writable folder and run **Start Tracking.bat**. On first launch the script creates a virtual environment and installs the pinned websockets dependency. The console launcher and developer tests are included in the source package.

## Remembered phones

Mimovira listens for incoming ARKit frames on the selected local subnet. It never scans the network. It asks once per new device ID after receiving three valid packets from that device within one second. Until you approve, no readings from that device enter tracking, calibration or recordings. Declining ignores that ID until you stop and start again.

- The local data/phone.json file holds up to 64 SHA-256 device fingerprints and the last PC and phone addresses. It excludes the original device identifier and subject name. Keep this folder private and retain it between launches. Portable backups omit these approvals.
- A remembered phone can change IP on the selected subnet. A changed device ID requires fresh approval. If the PC address changes, stop tracking, click **Refresh IP**, select the right adapter and update the Live Link Face target.
- Only one stream drives the model at a time. Stop streaming from the old phone before switching. After a 1.5 second gap the desktop can switch to another approved phone in a clean session. The subject stays locked for a given stream until you stop tracking.
- To remove phone approvals, stop tracking and open **Profiles → Data & privacy → Forget all phones**. This leaves VTS authorization and model profiles intact.
- For a local check without an iPhone, select **Demo motion**. For console use from source, approve the phone on the desktop first, then run **Start Headless.bat**. Console mode recognizes saved devices, never approves a new one and requires a restart to switch phones. Press Ctrl+C to exit.

## Keeping your settings

Use **Profiles → Export backup** to save your tuning and model profiles. To restore them, use **Import backup** and review the connection settings before confirming. Portable backups exclude phone approvals, VTS credentials, hotkeys, imported sleep clips and traces.

If you move the app to a new folder on the same PC, close Mimovira first and keep the entire private `data` folder together. Never include it in a public repository or release.

## Safe use

- Use a trusted private network. Allow only the iPhone address and the configured UDP port through Windows Firewall on the Private profile. Review broader existing Python rules. Mimovira does not change firewall settings or require router port forwarding.
- The sender's device ID is self-reported and can be copied. A fingerprint recognizes that ID without storing it in plain text. It cannot authenticate or encrypt UDP traffic. Only approve your own phone on a trusted network. Update address-specific firewall rules if the phone changes IP. Keep setup off your stream.
- A per-session burst budget allows up to 60 packets at once and refills at 240 packets per second. This limits decoding work. It cannot protect a saturated network.
- The WebSocket client uses a direct loopback connection. Windows checks the TCP peer image name and binds saved approval to the executable path and API port. This is a local consistency check, not a signature check. Use the standard VTube Studio.exe from a trusted installation.
- Windows protects saved plugin approval with user-scoped DPAPI. A working legacy tokens.json in the active data folder is migrated on Windows. Its plaintext file is removed only after the protected write succeeds. Migrated tokens without an executable path require fresh approval before use with a verified Windows process. On other platforms credentials remain in memory. Keep the whole data directory private.
- Eye samples and saved profiles contain personal values. Backups omit credentials and phone addresses. Check exported files before sharing. The backup import dialog previews ports and automatic connection options.
- If the model does not move, check the two addresses, firewall rule, VTS API port and input bindings. A rejected authorization stops reception. Review Connection Log before starting again.

## Recovery and privacy

- One desktop or console session can use a data folder at a time. An empty lock file may remain on disk. The OS releases its lock on exit. Restart after editing settings in another tool.
- Restore keeps the old settings and profiles in data/.restore-pending.json until both files have been checked. If the program stops mid-import, restart it in the same folder. If recovery fails, close the app and preserve the whole folder before attempting repairs. Never publish the journal.
- A damaged profile file opens in read-only recovery with automatic options off. Review the usable profile count under **Profiles → Data & privacy** before adopting recovered entries. The original backup stays in data. An unreadable or oversized file must be preserved and inspected separately.
- Phone addresses, approvals, preferences, calibration, profiles, shortcuts and imported motions remain local until removed. Stop tracking to forget the phone, clear local approvals, reset the current calibration or clear session diagnostics. Delete saved model profiles separately. Revoke plugin access separately in VTube Studio. To remove all local app data, close both launchers and remove the private data folder after saving anything needed. This does not erase backups or exports elsewhere.
- Eye recording stops with the session. Keep manually saved samples, diagnostic exports and traces private. They persist until you remove them. The bridge transfers numeric tracking data to the local VTS API.
- Close VTS before editing model links. Keep the original `Mimovira-*.bak` backup and the adjacent `.mimovira-links.json` record together with the model. Undo uses that record and skips rows changed since linking. If you already have a link record for the same model from a private build, make a copy with the current suffix before using Undo. For example, a model named `avatar.vtube.json` uses `avatar.vtube.json.mimovira-links.json`. If the record is missing, review a known backup manually.

## Eye tuning

For smooth partial closure, disable Fast Blink Detection and Stable Eyelids and set Resting Open below 1. With this configuration, use Eyes Closed calibration and Blink Gain for front-facing closure. For synchronized eyes during turns, choose Always and disable Eye Occlusion Hold. Use Never for independent winks. Reduce Blink Gain if a mild squint produces a full closure.

## Development and release checks

Run **Verify Windows.bat** in the extracted folder. It exercises the unit and local integration tests, Windows credential storage and process lookup, the GUI, phone approvals, reconnects and headless startup using temporary settings. It requires an interactive desktop. The local server tests use synthetic tracking data. Also test permission denial, reauthorization, tracking loss and recovery with a real phone and VTube Studio before publishing a release.

From an activated virtual environment, run the following commands for the standard test suite.

```powershell
python -I bootstrap.py
python -m unittest discover -v
```

The pinned dependency and allowed SHA-256 digest live in requirements.txt. The launcher checks the version at startup and pip verifies the wheel on installation. Never distribute your working data folder or virtual environment. Use a clean source tree for releases.

## Reproducible checks

Run the full suite without tracing. For optional branch coverage, install coverage.py in a separate development environment and run the commands below from the project root. The coverage loader excludes only two wall-clock assertions. The normal suite still runs both, along with deterministic scheduling and queue checks.

```powershell
python -m coverage run --branch --source=. --omit="tests/*" -m unittest tests.coverage_suite
python -m coverage report
python -m unittest tests.test_live_pipeline -v
python -m tests.benchmark > timings.jsonl
```

Use a quiet machine for timing. The benchmark collects three rounds at each simulated delay over a real loopback WebSocket. It reports confirmed updates per second and timing percentiles. It does not measure camera or render latency. The laboratory modules mapping_lab.py and tracking_lab.py handle local trace capture and replay. Input is limited to 64 MiB, 100,000 rows and 256 KiB per line.

The Windows verification workflow runs on pushes, pull requests and manual dispatch. To build and check fresh Windows packages, see [the packaging guide](packaging/BUILD.md). Before distributing builds, also check these on a real Windows desktop with VTube Studio and a phone.

- Run both launchers separately. Confirm a second launch cannot write the same data. Test at 100%, 125% and 150% display scaling.
- Approve, revoke, decline and reapprove VTS access. Verify a denied session releases UDP. Confirm the global shortcut stops working on exit.
- Test live eye closure, partial squints and turns, loss of tracking, sleep and recovery. Stop during an eye recording and start with another subject. Confirm the old recording is gone.
- Check profile import, interrupted saves on disposable data and link undo on a copy of a model. Run a long stream with OBS, export performance data and inspect CPU, memory and late frames.

## License

The source is distributed under the MIT license. See LICENSE and THIRD_PARTY_NOTICES.md. This project is independent of Live Link Face and VTube Studio.
