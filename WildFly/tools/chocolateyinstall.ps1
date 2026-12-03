$ErrorActionPreference = 'Stop'
$programFiles = (${env:ProgramFiles}, ${env:ProgramFiles(x86)} -ne $null)[0]
$installDir = "$programFiles\WildFly"

$packageArgs = @{
    PackageName = $env:ChocolateyPackageName
    UnzipLocation = $targetDir = $installDir
    Url = 'https://github.com/wildfly/wildfly/releases/download/42.0.1.Final/wildfly-42.0.1.Final.zip'
    Checksum = '58bf4e41f8667a18611faedaa52f52668c21508d0ee1f67a039b5be96b7373ee'
    ChecksumType = 'sha256'
}

Install-ChocolateyZipPackage @packageArgs
