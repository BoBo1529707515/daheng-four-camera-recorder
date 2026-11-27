param([switch]$ValidateOnly)
$ErrorActionPreference='Stop'
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
Add-Type -AssemblyName System.Windows.Forms
$appDir=$PSScriptRoot
$log=Join-Path $appDir 'install.log'
if($ValidateOnly){
    foreach($name in @('requirements.txt','config.json','4cam_gui_sdkrec.py','portable_config.py')) {
        if(-not(Test-Path -LiteralPath (Join-Path $appDir $name))){throw "Missing $name"}
    }
    Get-Content -LiteralPath (Join-Path $appDir 'config.json') -Raw | ConvertFrom-Json | Out-Null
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
        $installer=Join-Path $appDir 'python-3.13.5-amd64.exe'
        Invoke-WebRequest -UseBasicParsing -Uri 'https://www.python.org/ftp/python/3.13.5/python-3.13.5-amd64.exe' -OutFile $installer
        $signature=Get-AuthenticodeSignature -LiteralPath $installer
        if($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation'){throw 'Python installer signature verification failed.'}
        $pythonDir=Join-Path $appDir 'Python313'
        $proc=Start-Process -FilePath $installer -ArgumentList @('/passive','InstallAllUsers=0','Include_launcher=0','Include_test=0','PrependPath=0',('TargetDir="'+$pythonDir+'"')) -Wait -PassThru
        if($proc.ExitCode -notin @(0,3010)){throw "Python installation failed: $($proc.ExitCode)"}
        $python=Join-Path $pythonDir 'python.exe'
    }
    Write-Host '[2/4] Installing recorder dependencies...'
    $venvPython=Join-Path $appDir '.venv/Scripts/python.exe'
    if(-not(Test-Path -LiteralPath $venvPython)){Run-Checked $python @('-m','venv',(Join-Path $appDir '.venv'))}
    Run-Checked $venvPython @('-m','pip','install','--timeout','120','--retries','5','--only-binary=:all:','-r',(Join-Path $appDir 'requirements.txt'))
    Write-Host '[3/4] Finding Galaxy SDK...'
    $configPath=Join-Path $appDir 'config.json'
    $cfg=Get-Content -LiteralPath $configPath -Raw | ConvertFrom-Json
    $sdkCandidates=@($cfg.sdk_root,$env:GALAXY_SDK_ROOT,'E:/GalaxySDK/GalaxySDK','C:/Program Files/Daheng Imaging/GalaxySDK','C:/Program Files (x86)/Daheng Imaging/GalaxySDK')
    foreach($parent in @('C:/Program Files/Daheng Imaging','C:/Program Files (x86)/Daheng Imaging')){
        if(Test-Path -LiteralPath $parent){$sdkCandidates+=@(Get-ChildItem -LiteralPath $parent -Directory | Select-Object -ExpandProperty FullName)}
    }
    $sdk=$sdkCandidates | Where-Object {$_ -and (Test-Path -LiteralPath (Join-Path $_ 'Development/Samples/Python/gxipy'))} | Select-Object -First 1
    if(-not $sdk){
        [Windows.Forms.MessageBox]::Show('请选择已安装 Galaxy SDK 的根目录，里面应有 Development 和 APIDll。若尚未安装，取消后将打开大恒官方下载页。','大恒四相机安装') | Out-Null
        $dialog=New-Object Windows.Forms.FolderBrowserDialog
        $dialog.Description='选择 Galaxy SDK 根目录'
        if($dialog.ShowDialog() -eq 'OK' -and (Test-Path -LiteralPath (Join-Path $dialog.SelectedPath 'Development/Samples/Python/gxipy'))){$sdk=$dialog.SelectedPath}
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
    }else{
        Start-Process 'https://en.daheng-imaging.com/list-58-1.html'
        [Windows.Forms.MessageBox]::Show('录制软件与快捷方式已安装。请在官网安装 Galaxy Windows SDK（包含 USB3 驱动和 Python 开发组件），然后再次运行本安装程序定位 SDK。','还需安装相机驱动') | Out-Null
    }
}catch{
    [Windows.Forms.MessageBox]::Show(($_.Exception.Message+"`n安装日志："+$log),'安装未完成') | Out-Null
    Stop-Transcript
    exit 1
}
Stop-Transcript
