# Raspberry Pi commissioning

## Inspect before changing anything

Use an existing local terminal or an SSH connection you already control. Never expose SSH, the Pi-hole web interface or DNS to the public internet. If you have no existing remote access, attach a screen and keyboard. Keep a second way to reach the router.

The first check can be sent over an existing SSH connection from a Bash shell without installing files on the Pi. Replace the example alias with your own. If sudo requires a password, run the script from removable storage in an interactive terminal on the Pi.

```bash
ssh your-pi 'sudo -n bash -s' < ops/inspect-pi.sh
```

The read-only inventory prints the board model, kernel architecture, userspace width, OS, memory, storage, Python, available audio hardware, service state, ports, DHCP flag, lease count and recent aggregate DNS activity when available. It checks for a containerized Pi-hole too. Keep this output private. The absence of recent DNS queries does not prove that no clients depend on the Pi.

Use the existing OS if supported and patched. This installer targets Debian-based Raspberry Pi OS with Python 3.11+, systemd and ALSA. Check free disk, available RAM and whether your microphone offers a mono-compatible input. A 64-bit OS and USB conference microphone with a hardware mute switch are preferable. If an old OS or resource constraint prevents installation, leave the current boot device intact. Test a separate boot device only after a backup and explicit approval.

## Establish DNS and DHCP ownership

- Check the router's **LAN / DHCP server** settings, advertised DNS, IPv6 RDNSS or DHCPv6, and any DNS override under WAN. Compare them with the Pi's local addresses. Check manually configured devices, mesh access points and VPNs too.
- On a Windows client run `ipconfig /all` and `nslookup example.org`. Compare the DHCP Server, DNS Servers and default lookup server with the Pi. On Linux inspect `resolvectl status` or `nmcli device show`. A router may forward DNS to Pi-hole even when clients list only the router.
- Port 53 plus recent client queries suggests DNS use. Port 67, active leases, the client DHCP server address and the [Pi-hole DHCP setting](https://docs.pi-hole.net/ftldns/configfile/) help identify the DHCP server. Treat conflicting or inconclusive results as a dependency.

## Back up and keep Pi-hole

1. Export a Teleporter backup from the local Pi-hole administration settings. Save the router configuration, address reservations, DHCP range, lease duration, DNS settings, upstream resolvers and IPv6 settings privately.
2. Run `sudo bash ops/inspect-pi.sh --backup` from a local copy or send the script with `ssh your-pi 'sudo -n bash -s -- --backup' < ops/inspect-pi.sh`. This writes a root-only archive of known network and native Pi-hole configuration paths plus a consistent gravity database snapshot. It excludes DNS query history. For Docker, separately back up mounted data, Compose files and environment secrets. The host archive cannot capture arbitrary custom paths.
3. Copy the backups to encrypted storage off the Pi. Verify the archive with `sudo tar -tzf /root/groove-preflight.REPLACE/config.tgz` and check that the Teleporter file opens. Keep the originals until a restore has been verified.
4. **Leave Pi-hole running.** GROOVE opens no ports and changes no resolver or DHCP settings. Recheck client resolution after installation. Check CPU and memory before enabling visual telemetry.

## Only if you later decide to retire Pi-hole

No supplied script removes Pi-hole, disables network services, formats storage or changes the router. Obtain explicit confirmation before any such action. Do this separately during a maintenance window with local console access.

1. For DNS, configure the router's upstream resolver and LAN DNS advertisement to use the router's working resolver or another trusted resolver independent of the Pi. Update IPv6 and manual device settings. Save the previous values. Renew a test client's lease, reconnect it, and verify lookups and a real website. Allow old leases to expire or renew the remaining clients.
2. For DHCP, prepare the router's pool on the same subnet, gateway, reservations, lease time and DNS. Avoid overlapping active leases. Keep a client with a known working static address outside the pool for recovery. With approval, turn off Pi-hole DHCP and immediately enable the router DHCP service. Only one DHCP server should answer on that LAN. Never release the lease of your only remote management session.
3. On a separate Windows test client use `ipconfig /renew`, `ipconfig /flushdns`, `ipconfig /all` and `nslookup example.org`. Check another client, IPv6, gateway access, DNS and web browsing. If anything fails, disable the replacement DHCP service before restoring the original service and router settings. Reconnect test clients.
4. Only after verifying independence and receiving explicit approval should you plan a controlled Pi-hole outage or removal. Maintaining Pi-hole alongside GROOVE is supported.

## Option 1 — Use this Windows PC without public hosting

The PC and Pi should be on the same home network. In the router's connected devices list, look for the Pi under its configured hostname. If you have a screen and keyboard on the Pi, use `hostname -I` and `whoami`. A USB cable may supply power without providing any network connection. Connect the conference microphone to the Pi for the Pi agent to hear it.

Use your existing SSH account. Substitute your own SSH username and address in the commands. Verify the server fingerprint before accepting a new host key. Enter credentials only in the local terminal. The Windows helper requires SSH and noninteractive sudo on the Pi for the streamed inventory and SSH server check. If sudo needs a password, use the interactive preflight steps above. Do not weaken the Pi's sudo or SSH policy.

```powershell
$piTarget = 'yourname@raspberrypi.local'
.\ops\pi-local.ps1 -Target $piTarget -Action Inspect
```

Review the model, OS, audio input, Pi-hole and network dependencies. For the native configuration backup run

```powershell
.\ops\pi-local.ps1 -Target $piTarget -Action Backup
```

Complete the Teleporter and off-device backup steps above. Start the real local server in a separate PowerShell window using `.\ops\local.ps1 -Live`. Leave the domain blank. The demo on port 8118 cannot accept Pi messages. Keep the newly created environment files private. Set the optional AudD token in `.env.pi` locally before installation if recognition is desired. The agent starts muted with a new library.

```powershell
.\ops\pi-local.ps1 -Target $piTarget -Action Install
.\ops\pi-local.ps1 -Target $piTarget -Action Connect
```

The installer stages the Pi bundle and device file in a private directory on the Pi and installs the systemd service. Keep the Connect window open. The PC initiates SSH and requests a loopback-only reverse forward from the Pi's port 8000 to the PC's port 8000. This needs a trusted Pi with SSH forwarding permitted and that port free. No router port forwarding or new Windows firewall rule is needed. Use [the local owner page](http://127.0.0.1:8000/#/admin) to check the heartbeat. If the PC sleeps, the connection drops or the Pi restarts, rerun Connect. The server and SSH session on the PC must both be running for this mode.

To switch to a cloud backend later, stop the local tunnel, provision the HTTPS server and replace only the Pi service environment file with the matching cloud configuration. Restart the GROOVE service. See the [deployment guide](deploy.md).

## Option 2 — Install after preflight and cloud server setup

Use the [deployment guide](deploy.md) to create the HTTPS backend and matching Pi file. Copy only the Pi bundle and its own environment file over a trusted connection. Keep the target directory private.

```bash
ssh your-pi 'umask 077 && mkdir -p ~/groove'
scp dist/groove-pi.tar.gz .env.pi your-pi:groove/
ssh your-pi
cd ~/groove
chmod 600 .env.pi
tar -xzf groove-pi.tar.gz
nano .env.pi
sudo bash ops/install-pi.sh
sudo journalctl -u groove -n 40 --no-pager
```

Set `AUDD_TOKEN` locally. Keep `DEVICE_TOKEN` identical to the cloud value. The installer asks for confirmation, installs dependencies, creates a restricted service, copies the Pi file to `/etc/groove/agent.env`, and enables restart on crash and boot. It refuses to overwrite an existing installation. Securely archive the staging copy of the Pi secret. The service uses one numerical worker thread and keeps only budget counters on disk. Use `sudo systemctl stop groove` for service-level mute and `sudo systemctl start groove` to resume. To keep it stopped across reboots use `sudo systemctl disable --now groove`.

## Calibrate

Place the microphone close to one Edifier speaker, away from conversations and vibration. Start with the dashboard's microphone switch on and recognition and visuals off. A heartbeat arrives about every five seconds. Check the selected input and compare its level in silence, conversation and a playing record. Start at −43 dBFS. A less negative threshold is stricter. Choose an explicit input to avoid fallback to a different device after unplugging.

For hardware privacy use a microphone with a real electronic cut-off, an inline USB data/power switch or physically unplug it. An illuminated conference mute button may only signal conferencing software. Verify mute with the input meter before relying on it. Software mute takes effect on the next successful check-in. An in-flight provider request cannot be recalled.

Enable recognition only after checking placement, cost cap and consent from anyone nearby. Confirm a known song, a side change and a record stop. Stop the Pi service for 35 seconds to verify that the public page goes offline while the collection remains readable. Restart and check CPU, temperature, memory and API usage. Never depend on a runout alert to protect the stylus.
