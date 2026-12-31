param(
    [Parameter(Mandatory)]
    [string]$Address,

    [string]$OpenSsl = 'openssl'
)

$ErrorActionPreference = 'Stop'
if ($Address -notmatch '^(10\.|172\.(1[6-9]|2[0-9]|3[01])\.|192\.168\.)' -or
    [System.Net.IPAddress]::Parse($Address).ToString() -ne $Address) {
    throw 'Specify a private IPv4 address in dotted decimal notation.'
}

$root = Join-Path $PSScriptRoot "lan-local/$Address"
$tls = Join-Path $root 'tls'
$android = Join-Path $root 'android-res'
$raw = Join-Path $android 'raw'
$xml = Join-Path $android 'xml'
New-Item -ItemType Directory -Force $tls,$raw,$xml | Out-Null
$certificate = Join-Path $tls 'server.crt'
$key = Join-Path $tls 'server.key'
$hasCertificate = Test-Path -LiteralPath $certificate
$hasKey = Test-Path -LiteralPath $key
if ($hasCertificate -ne $hasKey) {
    throw 'The local TLS pair is incomplete. Restore the matching certificate and key.'
}

if (-not $hasCertificate) {
    & $OpenSsl req -x509 -newkey rsa:2048 -noenc -days 365 -sha256 `
        -subj '/CN=Inspecto LAN' -addext "subjectAltName=IP:$Address" `
        -addext 'basicConstraints=critical,CA:TRUE' -addext 'extendedKeyUsage=serverAuth' `
        -keyout $key -out $certificate
    if ($LASTEXITCODE) { throw 'OpenSSL certificate creation failed.' }
}

& $OpenSsl verify -CAfile $certificate -purpose sslserver -verify_ip $Address $certificate
if ($LASTEXITCODE) { throw 'The local certificate is invalid or does not match the requested address.' }

Copy-Item -LiteralPath $certificate -Destination (Join-Path $raw 'inspecto_lan_certificate.pem')
$config = @"
<?xml version="1.0" encoding="utf-8"?>
<network-security-config>
    <base-config cleartextTrafficPermitted="false" />
    <domain-config cleartextTrafficPermitted="false">
        <domain includeSubdomains="false">$Address</domain>
        <trust-anchors>
            <certificates src="@raw/inspecto_lan_certificate" />
        </trust-anchors>
    </domain-config>
</network-security-config>
"@
[System.IO.File]::WriteAllText((Join-Path $xml 'network_security_config.xml'), $config)
Write-Output "Android resources: $android"
