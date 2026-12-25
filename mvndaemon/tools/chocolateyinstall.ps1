$ErrorActionPreference = 'Stop'
$programFiles = (${env:ProgramFiles}, ${env:ProgramFiles(x86)} -ne $null)[0]
$installDir = "$programFiles\mvndaemon"

$packageArgs = @{
    PackageName      = $env:ChocolateyPackageName
    UnzipLocation    = $targetDir = $installDir
    Url64            = 'https://github.com/apache/maven-mvnd/releases/download/1.1.0/maven-mvnd-1.1.0-windows-amd64.zip'
    Checksum64       = 'b6a102a37de1224bc9ec6dcac0784ac1357311152da48b54a6f32aaf9b7691cf'
    ChecksumType64   = 'sha256'
}

Install-ChocolateyZipPackage @packageArgs
Install-ChocolateyPath $targetDir\maven-mvnd-1.1.0-windows-amd64\bin -PathType 'Machine'
