# Windows High-RAM Workstation Unlocker & Host Shield

Kernel parameter tuner (`desbloquear-limites-workstation.ps1`) and zero-dependency Python host shield (`vigia/`) designed for high-concurrency multi-agent Windows workstations (64 GB – 128 GB+ RAM) running dozens of parallel Node.js, Python, headless browser, and compiler processes.

## What It Solves
1. **Windows Non-Interactive Desktop Heap Exhaustion (`0xc0000142`)**: Expands `SharedSection` in `SubSystems\Windows` so background daemons and parallel CLI agents never fail to spawn.
2. **Ephemeral TCP Port Starvation**: Expands `MaxUserPort` to `65534` and lowers `TcpTimedWaitDelay` to `30s` for heavy local HTTP/MCP/CDP traffic.
3. **Orphan Zombie Reaper (`vigia/escudo`)**: Reaps orphaned `node`, `conhost`, headless browser, and timed-out worker processes while strictly protecting active user IDEs and foreground windows.

## Quick Start
```powershell
# 1. Tune Windows Workstation limits (Run in Elevated PowerShell, then reboot once)
powershell -ExecutionPolicy Bypass -File .\desbloquear-limites-workstation.ps1

# 2. Run a single host-shield inspection pass
python -m vigia --una-vez
```
