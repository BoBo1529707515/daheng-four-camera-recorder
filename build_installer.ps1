$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$out=Join-Path $root 'dist'
New-Item -ItemType Directory -Path $out -Force | Out-Null
$names=@('4cam_gui.py','4cam_gui_sdkrec.py','4cam_gui_nvenc.py','4cam_record.py','portable_config.py','config.json','requirements.txt','check_environment.py','start.cmd','check.cmd','setup.ps1','sdk_discovery.ps1','vendor_manifest.json','README.md')
$names+='USAGE_DETAILS.md'
Compress-Archive -LiteralPath @($names | ForEach-Object {Join-Path $root $_}) -DestinationPath (Join-Path $out 'payload.zip') -Force
$compiler=Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$resources=@(Get-ChildItem -LiteralPath (Join-Path $root 'vendor') -Recurse -File | ForEach-Object { '/resource:'+ $_.FullName+',vendor/'+$_.FullName.Substring((Join-Path $root 'vendor').Length+1).Replace('\','/') })
& $compiler /nologo /target:winexe /platform:x64 /reference:System.Windows.Forms.dll /reference:System.IO.Compression.dll /reference:System.IO.Compression.FileSystem.dll ('/resource:'+(Join-Path $out 'payload.zip')+',payload.zip') @resources ('/out:'+(Join-Path $out 'DahengRecorderSetup.exe')) (Join-Path $root 'Installer.cs')
if($LASTEXITCODE -ne 0){throw 'Installer compilation failed'}
Write-Output (Join-Path $out 'DahengRecorderSetup.exe')
