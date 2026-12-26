# Build, back up and deploy the existing GROVVE device; optionally publish GitHub.
[CmdletBinding()]
param(
    [ValidatePattern('^([A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*$')][string]$Target = 'groove@toastpi',
    [ValidateRange(1,65535)][int]$Port = 22,
    [switch]$BuildOnly,
    [switch]$InstallDependencies,
    [switch]$Push,
    [string]$CommitMessage = 'Deploy GROVVE update',
    [string[]]$Include = @()
)
$ErrorActionPreference = 'Stop'
if ($BuildOnly -and $Push) { throw 'BuildOnly cannot be combined with Push.' }
function Invoke-Checked {
    param([string]$Program, [string[]]$Arguments)
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed (exit $LASTEXITCODE)." }
}
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $tag = (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [guid]::NewGuid().ToString('N').Substring(0,8)
    $dist = Join-Path $root 'dist'
    New-Item -ItemType Directory -Force -Path $dist | Out-Null
    $archive = Join-Path $dist "groove-device-$tag.tar.gz"
    Write-Host 'Building the local Pi dashboard...'
    $oldNetlify = $env:VITE_NETLIFY
    try {
        Remove-Item Env:VITE_NETLIFY -ErrorAction SilentlyContinue
        if ($InstallDependencies -or !(Test-Path -LiteralPath 'frontend/node_modules')) {
            Invoke-Checked npm.cmd @('--prefix','frontend','ci')
        }
        Invoke-Checked npm.cmd @('--prefix','frontend','run','build')
    } finally { $env:VITE_NETLIFY = $oldNetlify }
    # Explicit file allowlist; never package local DBs, tokens, recordings or virtualenvs.
    $paths = @('alembic.ini','ops/install-device.sh','ops/update-device.sh','ops/pair.py','ops/pi-audio.sh')
    foreach ($folder in @('backend','agent','migrations','migrations/versions')) {
        foreach ($file in Get-ChildItem -LiteralPath $folder -File) {
            if ($file.Extension -in @('.py','.txt')) { $paths += "$folder/$($file.Name)" }
        }
    }
    $build = Get-Item -LiteralPath 'frontend/dist'
    foreach ($file in Get-ChildItem -LiteralPath $build.FullName -Recurse -File) {
        $relative = $file.FullName.Substring($root.Length + 1).Replace('\','/')
        if ($relative -match '(^|/)\.|\.(sqlite[0-9]*|db|env|pem|key|log)$') { throw "Unexpected build output: $relative" }
        $paths += $relative
    }
    foreach ($path in $paths) {
        $file = Get-Item -LiteralPath $path
        if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Not a regular package file: $path" }
    }
    if ('frontend/dist/index.html' -notin $paths) { throw 'Build output missing index.html.' }
    Invoke-Checked tar.exe (@('-czf', $archive) + $paths)
    Write-Host "Built: $archive"
    if ($BuildOnly) { return }

    if ($Push) {
        $branch = Invoke-Checked git.exe @('branch','--show-current')
        if ($branch -ne 'main') { throw 'Automatic GitHub publication expects the main branch.' }
        $newFiles = @(Invoke-Checked git.exe @('ls-files','--others','--exclude-standard'))
        $known = @('ops/deploy-device.ps1','ops/update-device.sh','tests/test_collection.py') + $Include
        $stageNew = @($newFiles | Where-Object { $_ -in $known })
        $unreviewed = @($newFiles | Where-Object { $_ -notin $known -and $_ -ne 'groove-update.tar.gz' })
        if ($unreviewed.Count) { throw "Unreviewed untracked files: $($unreviewed -join ', '). Use -Include with reviewed source paths, or commit them first." }
        foreach ($file in $stageNew) {
            if ($file -notmatch '^(ops|backend|agent|migrations|frontend|tests|docs)/[A-Za-z0-9_./-]+\.(ps1|sh|py|ts|tsx|css|mjs|js|json|md|html|svg|txt)$' -or $file -match '(^|/)\.|\.\.|(secret|password|credential|token)' ) { throw "Refusing to stage untracked file: $file" }
        }
        Write-Host 'Review Git status before deployment; tracked changes and the listed new source files will be eligible for publication.'
        Invoke-Checked git.exe @('status','--short')
        Invoke-Checked git.exe @('diff','HEAD','--stat')
        Write-Host "New source files: $($stageNew -join ', ')"
    }
    $ready = Read-Host "Deploy to $Target? This will briefly restart the three Pi services. Type DEPLOY to proceed"
    if ($ready -cne 'DEPLOY') { Write-Host 'Cancelled; archive retained.'; return }
    $common = @('-o','ConnectTimeout=10','-o','ForwardAgent=no','-o','ForwardX11=no','-o','StrictHostKeyChecking=yes')
    $ssh = $common + @('-p', "$Port",'-T',$Target)
    $scp = $common + @('-P', "$Port")
    $stage = Invoke-Checked ssh.exe ($ssh + @('umask 077 && mktemp -d "$HOME/groove-deploy-XXXXXXXX"'))
    if ($stage -isnot [string] -or $stage -cnotmatch '^/home/[A-Za-z0-9._-]+/groove-deploy-[A-Za-z0-9]{8}$') { throw 'Unable to verify private Pi staging directory.' }
    Write-Host "Pi staging directory: $stage"
    Invoke-Checked scp.exe ($scp + @($archive, "${Target}:$stage/update.tar.gz"))
    Invoke-Checked ssh.exe ($ssh + @("cd '$stage' && tar -xzf update.tar.gz && bash ops/update-device.sh backup"))
    $backupFolder = Join-Path $root 'backups'
    New-Item -ItemType Directory -Force -Path $backupFolder | Out-Null
    $backup = Join-Path $backupFolder "groove-pi-$tag.sqlite3"
    Invoke-Checked scp.exe ($scp + @("${Target}:$stage/backup.sqlite3", $backup))
    $remoteHash = Invoke-Checked ssh.exe ($ssh + @("cd '$stage' && cut -d ' ' -f 1 backup.sha256"))
    if ($remoteHash -isnot [string] -or $remoteHash -notmatch '^[a-f0-9]{64}$' -or (Get-FileHash -LiteralPath $backup -Algorithm SHA256).Hash -ine $remoteHash) { throw 'Off-device backup checksum did not match; no installation attempted.' }
    Write-Host "Verified off-device backup: $backup"
    Invoke-Checked ssh.exe ($ssh + @("cd '$stage' && bash ops/update-device.sh install"))
    Write-Host 'Pi deployment verified. The private stage and backup are kept for recovery.'
    if ($Push) {
        Invoke-Checked git.exe @('status','--short')
        $publish = Read-Host 'Pi verified. Review the Git status above, then type PUSH to stage, commit and push to origin/main'
        if ($publish -cne 'PUSH') { Write-Host 'GitHub publication cancelled.'; return }
        Invoke-Checked git.exe @('add','-u','--','.')
        if ($stageNew.Count) { Invoke-Checked git.exe (@('add','--') + $stageNew) }
        Invoke-Checked git.exe @('diff','--cached','--stat')
        $staged = @(Invoke-Checked git.exe @('diff','--cached','--name-only'))
        if ($staged | Where-Object { $_ -match '(^|/)(\.env($|\.)|backups/|data/)|\.(sqlite[0-9]*|db|pem|key|tar\.gz)$' -and $_ -ne '.env.example' }) { throw 'Sensitive/generated path staged. Review Git index before publishing.' }
        if ($staged.Count) {
            if ((Read-Host 'Review staged changes (git diff --cached); type COMMIT to publish') -cne 'COMMIT') { Write-Host 'Publication cancelled; staged changes retained for review.'; return }
            Invoke-Checked git.exe @('commit','-m',$CommitMessage)
        }
        Invoke-Checked git.exe @('push','origin','main')
        Write-Host 'GitHub push succeeded. Netlify will build automatically if connected to origin/main; verify its Deploys page.'
    }
} catch {
    Write-Warning "Deployment stopped: $($_.Exception.Message)"
    if ($stage) { Write-Warning "Retained Pi stage: $stage. Do not retry blindly after an installation failure; inspect services and previous release." }
    throw
} finally { Pop-Location }
