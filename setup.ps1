param([switch]$ValidateOnly)
$ErrorActionPreference='Stop'
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms
$appDir=$PSScriptRoot
. (Join-Path $appDir 'sdk_discovery.ps1')
$log=Join-Path $appDir 'install.log'
. (Join-Path $appDir 'sdk_discovery.ps1')
function Assert-BundledFiles {
    $manifest=Get-Content -LiteralPath (Join-Path $appDir 'vendor_manifest.json') -Raw | ConvertFrom-Json
    foreach($entry in $manifest.files){
        $file=Join-Path $appDir $entry.path
        if(-not [IO.File]::Exists($file)){throw "Missing bundled file: $($entry.path)"}
        if((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $entry.sha256){throw "Bundled file checksum mismatch: $($entry.path)"}
    }
}
if($ValidateOnly){
    foreach($name in @('requirements.txt','config.json','4cam_gui_sdkrec.py','portable_config.py')) {
        if(-not(Test-Path -LiteralPath (Join-Path $appDir $name))){throw "Missing $name"}
    }
    Get-Content -LiteralPath (Join-Path $appDir 'config.json') -Raw | ConvertFrom-Json | Out-Null
    Assert-BundledFiles
    Find-GalaxySdk @('Q:/missing-sdk') | Out-Null
    Write-Output 'Installer payload validation passed.'
    exit 0
}
Start-Transcript -LiteralPath $log -Append
function Run-Checked($exe,$arguments){
    & $exe @arguments
    if($LASTEXITCODE -ne 0){throw "Command failed ($LASTEXITCODE): $exe"}
}
try {
    if(-not [Environment]::Is64BitOperatingSystem){throw '64-bit Windows is required.'}
    Assert-BundledFiles
    Write-Host '[1/4] Preparing Python 3.13...'
    $pythonCandidates=@((Join-Path $appDir 'Python313/python.exe'),(Join-Path $env:LOCALAPPDATA 'Programs/Python/Python313/python.exe'))
    $python=$null
    foreach($candidate in $pythonCandidates){
        if(Test-Path -LiteralPath $candidate){
            & $candidate -c 'import sys,struct;sys.exit(0 if sys.version_info[:2]==(3,13) and struct.calcsize(chr(80))==8 else 1)'
            if($LASTEXITCODE -eq 0){$python=$candidate;break}
        }
    }
    if(-not $python){
        $installer=Join-Path $appDir 'vendor/python-3.13.5-amd64.exe'
        $pythonDir=Join-Path $appDir 'Python313'
        $proc=Start-Process -FilePath $installer -ArgumentList @('/passive','InstallAllUsers=0','Include_launcher=0','Include_test=0','PrependPath=0',('TargetDir="'+$pythonDir+'"')) -Wait -PassThru
        if($proc.ExitCode -notin @(0,3010)){throw "Python installation failed: $($proc.ExitCode)"}
        $python=Join-Path $pythonDir 'python.exe'
    }
    Write-Host '[2/4] Installing recorder dependencies...'
    $venvPython=Join-Path $appDir '.venv/Scripts/python.exe'
    if(-not(Test-Path -LiteralPath $venvPython)){Run-Checked $python @('-m','venv',(Join-Path $appDir '.venv'))}
    Run-Checked $venvPython @('-m','pip','install','--no-index','--find-links',(Join-Path $appDir 'vendor/wheels'),'--only-binary=:all:','-r',(Join-Path $appDir 'requirements.txt'))
    Write-Host '[3/4] Finding Galaxy SDK...'
    $configPath=Join-Path $appDir 'config.json'
    $cfg=Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    $sdk=Find-GalaxySdk @($cfg.sdk_root)
    if(-not $sdk){
        $sdkTarget=Join-Path $env:ProgramFiles 'Daheng Imaging/GalaxySDK'
        [Windows.Forms.MessageBox]::Show('即将安装包内的大恒官方 SDK 和相机驱动。请在厂家向导中保留 USB3 驱动和 Python 开发组件，完成后本程序会自动继续。若系统询问管理员权限，请允许。','安装相机驱动') | Out-Null
        $vendor=Start-Process -FilePath (Join-Path $appDir 'vendor/GalaxySDKSetup.exe') -ArgumentList @('/SP-',('/DIR="'+$sdkTarget+'"')) -Verb RunAs -Wait -PassThru
        if($vendor.ExitCode -notin @(0,3010)){throw "Galaxy SDK installation failed or cancelled: $($vendor.ExitCode)"}
        $sdk=Find-GalaxySdk @($sdkTarget)
        if(-not $sdk){throw 'Galaxy SDK Python components not found after installation. Rerun the vendor installer with Python samples enabled.'}
    }
    if($sdk){$cfg.sdk_root=$sdk.Replace('\','/')}
    if($cfg.staging_dir -eq 'C:/DahengRecordTemp'){$cfg.staging_dir='C:/Users/Public/DahengRecordTemp'}
    $cfg | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $configPath -Encoding UTF8
    Write-Host '[4/4] Creating desktop shortcuts...'
    $shell=New-Object -ComObject WScript.Shell
    $desktop=[Environment]::GetFolderPath('Desktop')
    foreach($item in @(@('大恒四相机录制','start.cmd'),@('大恒四相机环境检查','check.cmd'))){
        $link=$shell.CreateShortcut((Join-Path $desktop ($item[0]+'.lnk')))
        $link.TargetPath=Join-Path $appDir $item[1]
        $link.WorkingDirectory=$appDir
        $link.Save()
    }
    Run-Checked $venvPython @('-c','import numpy,av;from PyQt5 import QtCore;print(numpy.__version__,av.__version__,QtCore.QT_VERSION_STR)')
    if($sdk){
        Run-Checked $venvPython @('-c','from portable_config import setup_sdk;print(setup_sdk());import gxipy')
        [Windows.Forms.MessageBox]::Show('安装完成。请双击桌面的“大恒四相机录制”。换相机时修改 config.json 中的序列号。','安装完成') | Out-Null
    }
}catch{
    [Windows.Forms.MessageBox]::Show(($_.Exception.Message+"`n安装日志："+$log),'安装未完成') | Out-Null
    Stop-Transcript
    exit 1
}
Stop-Transcript
