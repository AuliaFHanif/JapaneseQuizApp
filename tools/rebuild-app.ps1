<#
.SYNOPSIS
Restore the Japanese Kanji Quiz app from mail-safe .txt attachments.

.DESCRIPTION
Restores a runnable app from either a mirrored mail-copies tree or a flat folder
of base64-encoded .txt email attachments. Each copy is strictly decoded to bytes
before placement and can be verified against MANIFEST.txt.

.PARAMETER Source
Directory containing the mirrored or flat mail-safe files. Default: the directory
containing this script, or the nearest parent app/mail-copies layout.

.PARAMETER Destination
Directory where the runnable app will be restored. Default: <Source>/restored-app.

.PARAMETER Force
Allow restoring into an existing non-empty destination.

.PARAMETER NoVerify
Skip SHA-256 verification even if MANIFEST.txt is present.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\rebuild-app.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\rebuild-app.ps1 -Source C:\mail -Destination C:\quiz -Force
#>
[CmdletBinding()]
param(
    [string]$Source,
    [string]$Destination,
    [switch]$Force,
    [switch]$NoVerify
)

$ErrorActionPreference = 'Stop'

function Find-DefaultSource {
    $start = $PSScriptRoot
    $candidate = $start
    while ($candidate) {
        $mailCopies = Join-Path $candidate 'mail-copies'
        if (Test-Path -LiteralPath $mailCopies -PathType Container) {
            return $mailCopies
        }
        if ((Test-Path (Join-Path $candidate 'index.html.txt')) -or
            (Test-Path (Join-Path $candidate 'app'))) {
            return $candidate
        }
        $parent = Split-Path -Parent $candidate
        if (-not $parent -or $parent -eq $candidate) {
            break
        }
        $candidate = $parent
    }
    return $start
}

function Decode-MailCopy {
    param([string]$CopyPath)

    $script:decodeFailed = $false
    try {
        $text = [IO.File]::ReadAllText($CopyPath)
        $compact = ($text -replace '\s', '')
        if (-not $compact) {
            throw "payload is empty"
        }
        if ($compact -notmatch '^[A-Za-z0-9+/]*={0,2}$') {
            throw "payload contains non-base64 characters"
        }
        if (($compact.Length % 4) -ne 0) {
            throw "payload has an invalid base64 length"
        }
        $bytes = [Convert]::FromBase64String($compact)
        if ([Convert]::ToBase64String($bytes) -ne $compact) {
            throw "payload is not canonical base64"
        }
        return $bytes
    }
    catch {
        Write-Host "DECODE FAILED: $CopyPath - $($_.Exception.Message)"
        $script:decodeFailed = $true
        $script:anyDecodeFailed = $true
        return $null
    }
}

function Get-FlatPlacement {
    param([string]$FileName)

    if ($FileName -eq 'index.html' -or $FileName -eq 'README.md' -or $FileName -eq 'rebuild-app.ps1') {
        return $FileName
    }
    if ($FileName -like '*.html') {
        if ($FileName -eq 'index.html') {
            return 'index.html'
        }
        return (Join-Path 'app' $FileName)
    }
    if ($FileName -eq 'srs.js' -or $FileName -eq 'storage.js' -or
        $FileName -eq 'dataManager.js' -or $FileName -eq 'customSetManager.js' -or
        $FileName -eq 'KanjiBank.js') {
        return (Join-Path 'app' $FileName)
    }
    if ($FileName -like 'questionData_*.js') {
        return (Join-Path (Join-Path 'app' 'data') $FileName)
    }
    return $null
}

function Test-MirroredLayout {
    param([string]$Root)

    if (Test-Path (Join-Path $Root 'app')) {
        $appDir = Join-Path $Root 'app'
        if (Get-ChildItem -LiteralPath $appDir -Filter '*.txt' -Recurse -File -ErrorAction SilentlyContinue | Select-Object -First 1) {
            return $true
        }
    }
    return $false
}

if (-not $Source) {
    $Source = Find-DefaultSource
}
if (-not (Test-Path -LiteralPath $Source -PathType Container)) {
    Write-Error "Source directory does not exist: $Source"
    exit 1
}
$Source = [IO.Path]::GetFullPath((Resolve-Path -LiteralPath $Source).Path)

if (-not $Destination) {
    $Destination = Join-Path $Source 'restored-app'
}
$Destination = [IO.Path]::GetFullPath($Destination)

if (Test-Path -LiteralPath $Destination) {
    $existingItems = Get-ChildItem -LiteralPath $Destination -Force -ErrorAction SilentlyContinue
    if ($existingItems.Count -gt 0 -and -not $Force) {
        Write-Host "Destination exists and is not empty: $Destination"
        Write-Host "Re-run with -Force to allow restoring into this destination."
        exit 2
    }
}
else {
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
}

$mirrored = Test-MirroredLayout -Root $Source
$restored = 0
$ignored = 0
$script:decodeFailed = $false
$script:anyDecodeFailed = $false

if ($mirrored) {
    Write-Host "Layout detected: mirrored"
    $copies = Get-ChildItem -LiteralPath $Source -Recurse -File -Filter '*.txt' |
        Where-Object { $_.Name -ne 'MANIFEST.txt' }
    foreach ($copy in $copies) {
        if ($copy.Name -eq 'RESTORE-INSTRUCTIONS.md.txt') {
            Write-Host "Delivery instructions ignored: RESTORE-INSTRUCTIONS.md.txt (not app content)."
            $ignored++
            continue
        }
        $relative = $copy.FullName.Substring($Source.Length).TrimStart('\', '/')
        $relative = $relative.Substring(0, $relative.Length - 4)
        $target = Join-Path $Destination $relative
        $targetDir = Split-Path -Parent $target
        if (-not (Test-Path -LiteralPath $targetDir)) {
            New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
        }
        $decoded = Decode-MailCopy -CopyPath $copy.FullName
        if ($script:decodeFailed -or $null -eq $decoded) {
            continue
        }
        [IO.File]::WriteAllBytes($target, $decoded)
        $restored++
    }
}
else {
    Write-Host "Layout detected: flat"
    $copies = Get-ChildItem -LiteralPath $Source -Recurse -File -Filter '*.txt' |
        Where-Object { $_.Name -ne 'MANIFEST.txt' }
    foreach ($copy in $copies) {
        if ($copy.Name -eq 'RESTORE-INSTRUCTIONS.md.txt') {
            Write-Host "Delivery instructions ignored: RESTORE-INSTRUCTIONS.md.txt (not app content)."
            $ignored++
            continue
        }
        $strippedName = $copy.Name.Substring(0, $copy.Name.Length - 4)
        $placement = Get-FlatPlacement -FileName $strippedName
        if (-not $placement) {
            Write-Host "Ignored unrecognised file: $($copy.Name)"
            $ignored++
            continue
        }
        $target = Join-Path $Destination $placement
        $targetDir = Split-Path -Parent $target
        if (-not (Test-Path -LiteralPath $targetDir)) {
            New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
        }
        $decoded = Decode-MailCopy -CopyPath $copy.FullName
        if ($script:decodeFailed -or $null -eq $decoded) {
            continue
        }
        [IO.File]::WriteAllBytes($target, $decoded)
        $restored++
    }
}

$failed = $script:anyDecodeFailed
if ($NoVerify) {
    Write-Host "VERIFICATION SKIPPED (-NoVerify): MANIFEST.txt was not checked."
}
else {
    $manifest = Join-Path $Source 'MANIFEST.txt'
    if (Test-Path -LiteralPath $manifest -PathType Leaf) {
        $verified = 0
        $mismatch = 0
        $missing = 0
        $mismatchNames = @()

        foreach ($line in Get-Content -LiteralPath $manifest) {
            if ($line.StartsWith('#') -or $line.Length -eq 0) {
                continue
            }
            $parts = $line -split "`t", 2
            if ($parts.Count -ne 2 -or $parts[0].StartsWith('COUNT')) {
                continue
            }
            $relative = $parts[0].Replace('/', '\')
            $expected = $parts[1].Trim().ToLowerInvariant()
            $restoredFile = Join-Path $Destination $relative
            if (-not (Test-Path -LiteralPath $restoredFile -PathType Leaf)) {
                $missing++
                $failed = $true
                continue
            }
            $actual = (Get-FileHash -LiteralPath $restoredFile -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actual -eq $expected) {
                $verified++
            }
            else {
                $mismatch++
                $failed = $true
                $mismatchNames += $parts[0]
            }
        }

        Write-Host "verified $verified | mismatch $mismatch | missing $missing"
        foreach ($name in $mismatchNames) {
            Write-Host "MISMATCH: $name"
        }
        if ($missing -gt 0) {
            Write-Host "Missing required manifest files: $missing"
        }
    }
    else {
        Write-Host "MANIFEST.txt not present; verification unavailable."
    }
}

Write-Host "Files restored: $restored"
Write-Host "Destination: $Destination"
Write-Host "Run it: start index.html"
Write-Host "Or serve it: python -m http.server 8000"
Write-Host "(Run from the destination directory.)"

$dataFiles = Get-ChildItem -LiteralPath (Join-Path $Destination 'app\data') -Filter '*.js' -File -ErrorAction SilentlyContinue
if (-not $dataFiles -or $dataFiles.Count -eq 0) {
    Write-Host "WARNING: destination is missing app\data\*.js; there is nothing to quiz."
}

if ($failed) {
    exit 1
}
exit 0
