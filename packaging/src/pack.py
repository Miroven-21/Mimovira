from pathlib import Path as P
import hashlib, shutil, zipfile, os, subprocess
def sha(payload):
    return hashlib.sha256(payload).hexdigest()
src=P('project')
out=P('dist/Mimovira')
rt=out/'_runtime'
ap=rt/'app'
py=P('python')
assert (out/'Mimovira.exe').exists()
assert 'VERSION = "0.1.0"' in (src/'identity.py').read_text()
def copy(f,d):
    d.parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(f,d)
for name in ['python312.dll','vcruntime140.dll','vcruntime140_1.dll']:
    copy(py/name,rt/name)
for f in (py/'DLLs').iterdir():
    if f.suffix.lower() in ('.dll','.pyd') and 'test' not in f.name and f.stem not in ('_msi','sqlite3','_sqlite3','winsound','_wmi'):
        copy(f,rt/'DLLs'/f.name)
for lib in ('tcl8','tcl8.6','tk8.6'):
    shutil.copytree(py/'tcl'/lib,rt/'tcl'/lib,dirs_exist_ok=True,ignore=shutil.ignore_patterns('demos','*.lib','*.pdb'))
with zipfile.ZipFile(rt/'python312.zip','w',compression=zipfile.ZIP_STORED) as z:
    for f in sorted((py/'Lib').rglob('*.py')):
        name=f.relative_to(py/'Lib')
        if name.parts[0] not in ('site-packages','ensurepip','idlelib','venv','test','turtledemo','sqlite3','msilib','lib2to3') and 'test' not in name.parts:
            z.writestr(zipfile.ZipInfo(name.as_posix()),f.read_bytes())
(rt/'python312._pth').write_bytes(b'python312.zip\r\nDLLs\r\napp\r\npackages\r\n')
for f in sorted(src.glob('*.py')):
    if f.name not in ('verify_windows.py','headless.py'):
        copy(f,ap/f.name)
copy(P('src/desktop.py'),ap/'desktop.py')
copy(src/'requirements.txt',ap/'requirements.txt')
for f in (src/'assets').glob('*.png'):
    copy(f,ap/'assets'/f.name)
assert len(list((ap/'assets').glob('*.png')))==31
whl=P('websockets-17.4-py3-none-any.whl')
assert sha(whl.read_bytes())=='c6bd2c9781915592b209160d0f017d4c7c82ad53075e6b0c24d2a89299e7f9e9'
with zipfile.ZipFile(whl) as z:
    z.extractall(rt/'packages')
copy(src/'LICENSE',out/'LICENSE.txt')
shutil.copytree(src/'licenses',rt/'licenses',dirs_exist_ok=True)
shutil.copytree('notices',rt/'licenses',dirs_exist_ok=True)
copy(py/'LICENSE.txt',rt/'licenses'/'Bundled-Python.txt')
notices=(src/'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
notices=notices.replace("The BAT launcher uses the computer's Python 3.11 or 3.12 / Tcl/Tk 8.6 and the project's websockets 17.4 dependency.",'This desktop build contains CPython 3.12.16 (python-build-standalone 20261215, x86_64 Windows), Tcl/Tk 8.6 and websockets 17.4. The runtime is trimmed for this application. It includes OpenSSL 3.5.10, libffi, zlib, Expat, liblzma and Microsoft Visual C++ runtime components.').replace('it in the','it in the')
(rt/'THIRD_PARTY_NOTICES.md').write_text(notices,encoding='utf-8')
copy(P('src/Readme.txt'),out/'Readme.txt')
files=sorted(f for f in out.rglob('*') if f.is_file())
assert all(f.relative_to(out).parts[0] in ('_runtime','LICENSE.txt','Mimovira.exe','Readme.txt') for f in files)
assert not any(f.suffix in ('.pyc','.log','.bat','.bak') or 'data' in f.relative_to(out).parts for f in files)
with zipfile.ZipFile('output/Mimovira-0.1.0-Portable-x64.zip','w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
    for f in files:
        z.write(f,f.relative_to(out.parent).as_posix())
def win(f):
    s=str(f.relative_to(out)).replace('/','\\')
    assert not any(c in s for c in ('$', '"', '*','?'))
    return '$INSTDIR\\'+s
with open('uninstall.nsh','w',encoding='utf-8') as h:
    for f in files:
        print('Delete "'+win(f)+'"',file=h)
    for d in sorted((f for f in out.rglob('*') if f.is_dir()),key=lambda f:-len(f.parts)):
        print('RMDir "'+win(d)+'"',file=h)
print(len(files),'files',sum(f.stat().st_size for f in files),'bytes')
