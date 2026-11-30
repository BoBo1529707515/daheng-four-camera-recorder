function Find-GalaxySdk {
    param([string[]]$Preferred=@())
    $candidates=@($Preferred)+@($env:GALAXY_SDK_ROOT,'E:/GalaxySDK/GalaxySDK','C:/Program Files/Daheng Imaging/GalaxySDK','C:/Program Files (x86)/Daheng Imaging/GalaxySDK')
    foreach($parent in @('C:/Program Files/Daheng Imaging','C:/Program Files (x86)/Daheng Imaging')){
        if([IO.Directory]::Exists($parent)){
            $candidates+=@([IO.Directory]::GetDirectories($parent))
        }
    }
    foreach($candidate in $candidates){
        if(-not $candidate){continue}
        # .NET path checks do not resolve PowerShell drives and return false for absent volumes.
        if([IO.Directory]::Exists([IO.Path]::Combine($candidate,'Development/Samples/Python/gxipy'))){return $candidate}
    }
    return $null
}
