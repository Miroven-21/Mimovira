Mimovira 0.1.0 | Public beta | Windows 10 and 11 (64-bit)

Getting started

1. For the portable version, extract the complete ZIP to a writable folder.
   Keep Mimovira.exe and _runtime together. Python is included.
2. Open VTube Studio, load a model and enable plugin API access (port 8001).
3. Open Mimovira from Start or double-click Mimovira.exe.
4. On a trusted private network, copy the PC address from the dashboard.
   In Live Link Face on iPhone, select Live Link (ARKit), enable Stream
   Head Rotation and add the PC address as a target on UDP 11111. Enable LIVE.
5. Click Start tracking. Approve your phone and allow Mimovira in VTube Studio.
   Look straight ahead, relax your face and click Calibrate.

If needed, limit the Windows Firewall rule to your phone's IPv4 address and
the selected UDP port on private networks. Never forward this port publicly.
IDs are self-reported and UDP traffic is unencrypted.

Settings and updates

Data is saved in the private data folder next to Mimovira.exe. For the
installer this is %LOCALAPPDATA%\Programs\Mimovira\data. The uninstaller
keeps this folder. Close Mimovira before updating. Export a backup under
Profiles before changing versions. To preserve trusted devices on the same
Windows account, keep the entire data folder when moving the portable app.
Do not share that folder, local logs, model files or credentials.

Use Profiles > Data & privacy > Forget all phones to clear approvals.
Revoke plugin authorization in VTube Studio separately. To remove saved data,
close the app and delete its data folder only after backing up what you need.

See _runtime\THIRD_PARTY_NOTICES.md and _runtime\licenses for notices.
