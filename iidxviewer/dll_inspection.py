"""Run AFP metadata in an isolated Windows process, always from copied libraries."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

from .afp import restore
from .engines import PE


def run_worker(command, *, timeout, creationflags=0, input_data=None):
    # The backend's stdin is the native client's JSON-lines channel. prlctl
    # changes stdin's file flags and may consume input. Give helpers their own
    # payload pipe (or null device), never the native client's protocol pipe.
    stdin = dict(stdin=subprocess.DEVNULL) if input_data is None else dict(input=input_data)
    return subprocess.run(command, **stdin, capture_output=True,
                          timeout=timeout, creationflags=creationflags)


def parallels_vm(prlctl):
    """Use an explicit VM or an unambiguous running Windows guest. Never boot one."""
    if configured := os.environ.get('IIDX_WINDOWS_VM'):
        return configured
    result = run_worker([str(prlctl), 'list', '-j', '-o', 'name,status,ostemplate'], timeout=8)
    try:
        entries = json.loads(result.stdout)
    except (ValueError, UnicodeError):
        entries = []
    names = [vm['name'] for vm in entries if isinstance(vm, dict) and vm.get('name')
             and vm.get('status') == 'running' and str(vm.get('ostemplate')).startswith('win-')]
    if 'Windows 11' in names:
        return 'Windows 11'
    if len(names) > 1:
        raise ValueError('多个 Windows 正在运行，请通过 IIDX_WINDOWS_VM 指定虚拟机')
    if not names:
        raise ValueError('读取 DLL 需登录 Parallels Windows')
    return names[0]


def windows_share(path):
    path = Path(path).resolve()
    parts = path.parts
    if len(parts) > 3 and parts[1] == 'Volumes':
        return '\\\\Mac\\'+'\\'.join(parts[2:])
    try:
        return '\\\\Mac\\Home\\'+str(path.relative_to(Path.home())).replace('/', '\\')
    except ValueError:
        raise ValueError('请将资源放入 Windows 共享目录') from None


def prepare_job(package, library):
    library = Path(library)
    pe = PE(library.read_bytes())
    if pe.arch != 'x64':
        raise ValueError('运行库为 '+pe.arch+'；DLL 读取仅支持 x64，将使用格式解析')
    export = next((name for name in pe.exports if re.fullmatch(r'.+[0-9a-fA-F]{6}', name)
                   and name.endswith('000044')), None)
    if export is None:
        raise ValueError('此 DLL 暂不支持动画读取')
    libraries, seen = [], set()
    available = {p.name.lower(): p for p in library.parent.iterdir() if p.is_file() and p.suffix.lower() == '.dll'}
    def add(path):
        key = path.name.lower()
        if key in seen:
            return
        seen.add(key)
        data = path.read_bytes()
        if len(data) > 64*1024*1024:
            raise ValueError('运行库过大')
        libraries.append(dict(path=str(path), sha256=hashlib.sha256(data).hexdigest()))
        for name in PE(data).imports:
            dependency = available.get(name.lower())
            if dependency:
                add(dependency)
    add(library)
    animations = []
    for name, asset in package.files.items():
        if name.startswith('afp/') and name.count('/') == 1 and not name.endswith('.xml'):
            bsi = package.files.get('afp/bsi/'+name[4:])
            data = restore(asset.read(), bsi.read() if bsi else b'')
            animations.append(dict(name=name, data=base64.b64encode(data).decode('ascii')))
    if not animations:
        raise ValueError('此资源没有 AFP 动画')
    return dict(library_name=library.name, export=export, libraries=libraries, animations=animations)


# Keep the command line below Parallels Tools' session limit. Run the installed
# Windows helper and send only job data on stdin. The guest owns its temp copies.
PARALLELS_INSPECT = r"""$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=New-Object Text.UTF8Encoding($false)
foreach($root in 'BEMANIResourceManager','BEMANI素材管理器'){
  $cache="$env:LOCALAPPDATA\$root\runtime"
  if(!(Test-Path $cache)){continue}
  foreach($dir in (Get-ChildItem $cache -Directory | Sort-Object LastWriteTime -Descending)){
    $base=$dir.FullName
    $py="$base\.venv\Scripts\python.exe"
    $worker="$base\iidxviewer\dll_worker.py"
    if($dir.Name -notmatch '^[a-f0-9]{64}$' -or !(Test-Path "$base\.ready") -or
       [IO.File]::ReadAllText("$base\.ready").Trim() -ne $dir.Name -or
       !(Test-Path $py) -or !(Test-Path $worker)){continue}
    $tmp=Join-Path ([IO.Path]::GetTempPath()) ('bemani-dll-'+[guid]::NewGuid())
    $null=New-Item -ItemType Directory $tmp
    try {
      $job="$tmp\request.json"
      [IO.File]::WriteAllBytes($job,[Convert]::FromBase64String([Console]::In.ReadToEnd()))
      & $py -I -B $worker $job
      $code=$LASTEXITCODE
    } finally {Remove-Item -LiteralPath $tmp -Recurse -Force}
    exit $code
  }
}
'{"ok":false,"error":"请先在 Windows 中启动一次本软件"}'
exit 1
"""


def inspect_package(package, library):
    job = prepare_job(package, library)
    worker = Path(__file__).with_name('dll_worker.py')
    if os.name == 'nt':
        with tempfile.TemporaryDirectory(prefix='bemani-inspect-', ignore_cleanup_errors=True) as directory:
            request = Path(directory)/'request.json'
            request.write_text(json.dumps(job), encoding='utf-8')
            result = run_worker([sys.executable, str(worker), str(request)],
                                timeout=45, creationflags=subprocess.CREATE_NO_WINDOW)
            # Windows may briefly retain mapped DLL files after process exit.
            # A cleanup race must not discard a successful metadata response.
            copies = Path(directory)/'libraries'
            for attempt in range(8):
                try:
                    shutil.rmtree(copies)
                    break
                except FileNotFoundError:
                    break
                except PermissionError:
                    time.sleep(.05)
    else:
        prlctl = Path('/Applications/Parallels Desktop.app/Contents/MacOS/prlctl')
        if not prlctl.exists():
            raise ValueError('读取 DLL 需登录 Parallels Windows')
        # Stream an owned request pipe to the guest. No host-share path or
        # write access inside the signed app is needed for the helper/job.
        for item in job['libraries']:
            item['path'] = windows_share(item['path'])
        payload = base64.b64encode(json.dumps(job).encode())
        encoded = base64.b64encode(PARALLELS_INSPECT.encode('utf-16-le')).decode('ascii')
        command = [str(prlctl), 'exec', parallels_vm(prlctl), '--current-user',
                   'powershell.exe', '-NoProfile', '-EncodedCommand', encoded]
        result = run_worker(command, timeout=60, input_data=payload)
    text = result.stdout.decode('utf-8-sig', 'replace')
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith('{')]
    if not lines:
        raise ValueError('DLL 读取未完成：'+result.stderr.decode('utf-8', 'replace')[-700:])
    reply = json.loads(lines[-1])
    if not reply.get('ok'):
        raise ValueError(reply.get('error', 'DLL 无法识别此动画'))
    reply['transport'] = 'local' if os.name == 'nt' else 'Parallels'
    return reply
