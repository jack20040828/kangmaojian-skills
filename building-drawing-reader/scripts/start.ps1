# Windows PowerShell 5.1 / PowerShell 7. Only discover already installed runtimes.
[CmdletBinding()]
param(
    [ValidateSet('auto','pdf','dwg','t20','all')][string]$Task='auto',
    [string]$Knowledge, [string]$Cad, [string]$Tianzheng, [string]$Project,
    [string]$Python, [switch]$Refresh, [switch]$InstallDependencies,
    [switch]$Approved, [switch]$Status
)
$ErrorActionPreference='Stop'
$baseDir=if($env:BUILDING_REVIEW_HOME){ $env:BUILDING_REVIEW_HOME }else{ Join-Path $env:LOCALAPPDATA 'BuildingReview' }
if (-not $env:BUILDING_REVIEW_HOME -and $env:LOCALAPPDATA -like '*#!sandbox*') { $baseDir=Join-Path $env:USERPROFILE 'AppData\Local\BuildingReview' }
$choices=[System.Collections.Generic.List[string]]::new()
function Add-BuildingPythonCandidate([string]$PathText) {
    if ($PathText -and (Test-Path -LiteralPath $PathText -PathType Leaf -ErrorAction SilentlyContinue) -and $PathText -notmatch '\\Microsoft\\WindowsApps\\' -and $PathText -match '\\python(?:3(?:\.\d+)?)?\.exe$') {
        if (-not $choices.Contains($PathText)) { $choices.Add($PathText) }
    }
}
if($Python) { Add-BuildingPythonCandidate $Python }
else {
    Add-BuildingPythonCandidate (Join-Path $baseDir 'venv\Scripts\python.exe')
    if(-not $Refresh) {
        try {
            $state=Get-Content -LiteralPath (Join-Path $baseDir 'settings.json') -Raw -Encoding UTF8 | ConvertFrom-Json
            Add-BuildingPythonCandidate $state.python
        } catch {}
    }
    $launcher=Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $registered=@()
    if ($launcher -and $launcher.Source -notmatch '\\Microsoft\\WindowsApps\\') {
        try { $registered=@(& $launcher.Source -0p 2>$null) } catch {}
    }
    foreach($v in @('3.12','3.11','3.13')) {
        $short=$v.Replace('.','')
        foreach ($reg in @('HKCU:\Software\Python\PythonCore','HKLM:\Software\Python\PythonCore')) {
            try {
                $key=Get-Item -LiteralPath "$reg\$v\InstallPath"
                Add-BuildingPythonCandidate $key.GetValue('ExecutablePath')
                Add-BuildingPythonCandidate (Join-Path $key.GetValue('') 'python.exe')
            } catch {}
        }
        foreach($row in $registered) {
            if ($row.Contains($v) -and $row -match '([A-Za-z]:\\.*\\python\.exe)\s*$') { Add-BuildingPythonCandidate $Matches[1] }
        }
        Add-BuildingPythonCandidate "$env:LOCALAPPDATA\Programs\Python\Python$short\python.exe"
        Add-BuildingPythonCandidate "$env:USERPROFILE\AppData\Local\Programs\Python\Python$short\python.exe"
        Add-BuildingPythonCandidate "$env:ProgramFiles\Python$short\python.exe"
    }
    foreach ($app in @(Get-Command python.exe,python3.exe -CommandType Application -All -ErrorAction SilentlyContinue)) {
        Add-BuildingPythonCandidate $app.Source
    }
}
$selected=$null
$bestCost=1000
foreach($exe in $choices){
    try {
        $cost=& $exe -B -X utf8 -c "import sys,importlib.util as u; print(1000 if sys.version_info[:2] not in ((3,11),(3,12),(3,13)) or sys.maxsize<2**32 else 10*sum(u.find_spec(x) is None for x in ['pymupdf','PIL','win32com'])+int(sys.version_info.minor!=12))" 2>$null
        if($LASTEXITCODE -eq 0 -and "$cost" -match '^\d+$' -and [int]$cost -lt $bestCost) {
            $selected=$exe
            $bestCost=[int]$cost
            if ($bestCost -eq 0) { break }
        }
    }catch{}
}
if(-not $selected) {
    [pscustomobject]@{status='python_missing'; next='未找到可用的 64 位 Python 3.11 至 3.13。建议安装 Python 3.12（64 位），或提供已有 python.exe 的完整路径。';need_knowledge=((Split-Path (Split-Path $PSScriptRoot -Parent) -Leaf) -eq 'building-fire-review-lite' -and -not (Test-Path -LiteralPath (Join-Path $baseDir 'settings.json')))} | ConvertTo-Json -Compress
    exit 2
}
$parameters=@('-B','-X','utf8',(Join-Path $PSScriptRoot 'doctor.py'),'--task',$Task)
if ($Knowledge) {$parameters+=@('--kb',$Knowledge)}
if ($Cad) {$parameters+=@('--cad',$Cad)}
if ($Tianzheng) {$parameters+=@('--t20',$Tianzheng)}
if ($Project) {$parameters+=@('--project',$Project)}
if ($Refresh) {$parameters+='--refresh'}
if ($InstallDependencies) {$parameters+='--install'}
if ($Approved) {$parameters+='--approved'}
if ($Status) {$parameters+='--status'}
$oldEncoding=[Console]::OutputEncoding
try {
    [Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
    & $selected @parameters
    $code=$LASTEXITCODE
} finally {
    [Console]::OutputEncoding=$oldEncoding
}
exit $code
