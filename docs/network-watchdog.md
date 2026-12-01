# Network watchdog

The timer checks the configured router about every five minutes. Existing
installations with two targets use the fallback as the router. Single-target
installations use the configured target. NAS probes never run from the timer.

After the configured consecutive ping failures, one final ping confirms the
failure before the watchdog requests a reboot. The persisted guard allows one
reboot per outage and re-arms after healthy checks at least five minutes apart.
