# Windows helper for a Pi that can already accept SSH from this PC.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^([A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9][A-Za-z0-9.-]*$')][string]$Target,
    [ValidateSet('Inspect','Backup','Install','Connect')][string]$Action = 'Inspect',
    [ValidateRange(1,65535)][int]$Port = 22
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$common = @('-o','ConnectTimeout=8','-o','ForwardAgent=no','-o','ForwardX11=no')
$connection = $common + @('-p',"$Port")
function Read-GroovePiInventory {
    param([switch]$Backup)
    $arguments = if ($Backup) { '--backup' } else { '' }
    # Keep scripts off the Pi during inspection. Root inspection requires noninteractive sudo.
    $scriptText = Get-Content -Raw -Encoding utf8 -LiteralPath 'ops/inspect-pi.sh'
    $scriptText | ssh.exe @connection -T $Target "tr -d '\r' | sudo -n bash -s -- $arguments"
    if ($LASTEXITCODE) {throw 'Inspection failed. Check SSH and the host key. If sudo requires a password, use the interactive Pi instructions in docs/pi.md.'}
}
switch ($Action) {
    'Inspect' { Read-GroovePiInventory }
    'Backup' { Read-GroovePiInventory -Backup }
    'Install' {
        if (!(Test-Path -LiteralPath '.env.pi') -or !(Test-Path -LiteralPath 'dist/groove-pi.tar.gz')) {
            throw 'Create the local credentials with python -m ops.configure and the bundle with python -m ops.bundle.'
        }
        if (!(Select-String -Path .env.pi -Pattern '^GROOVE_URL=http://127\.0\.0\.1:8000$' -Quiet)) {
            throw 'Install here is only for a local PC backend. For HTTPS follow docs/pi.md.'
        }
        Read-GroovePiInventory
        $ready = Read-Host 'After verifying the Pi, network services and off-device backup, type READY to stage GROOVE'
        if ($ready -cne 'READY') {throw 'Staging cancelled.'}
        $folder = ssh.exe @connection -T $Target 'umask 077 && mktemp -d "$HOME/groove-XXXXXXXX"'
        if ($LASTEXITCODE -or $folder -isnot [string] -or $folder -cnotmatch '^/home/[a-zA-Z0-9._-]+/groove-[a-zA-Z0-9]{8}$') {
            throw 'Could not verify the private staging directory. Use the manual install instructions.'
        }
        scp.exe @common -P $Port dist/groove-pi.tar.gz .env.pi "$Target`:$folder/"
        if ($LASTEXITCODE) {throw 'Transfer failed.'}
        ssh.exe @connection -t $Target "cd '$folder' && chmod 600 .env.pi && tar -xzf groove-pi.tar.gz && sudo bash ops/install-pi.sh --pc"
        if ($LASTEXITCODE) {throw 'Pi setup did not finish. Check the service and installation output.'}
        Write-Output "Staged files are in the private directory $folder. Keep the token private."
    }
    'Connect' {
        $live = Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/live' -TimeoutSec 5
        if ($live.demo -ne $false) {throw 'Start the real local backend first.'}
        # Never request a remote forward if the SSH server would force a wildcard bind.
        $check = 'set -- $SSH_CONNECTION; sudo -n /usr/sbin/sshd -T -C user=$(id -un),host=$1,addr=$1,laddr=$3,lport=$4 | grep -Ex "gatewayports (no|clientspecified)"'
        ssh.exe @connection -T $Target $check
        if ($LASTEXITCODE) { throw 'Could not confirm loopback-only forwarding. No tunnel was opened.' }
        Write-Output 'Leave this window open for the Pi. Ctrl+C disconnects it.'
        ssh.exe @connection -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=20 -o ServerAliveCountMax=3 -R '127.0.0.1:8000:127.0.0.1:8000' $Target
        if ($LASTEXITCODE) {throw 'The SSH connection ended. Verify the Pi and port availability.'}
    }
}
