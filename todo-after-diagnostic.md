# To do once the field diagnostic finishes and Docker is back up

**Disable open-webui's always-restart policy** — it was set to `always`, which
caused it to auto-restart and re-grab the GPU mid-diagnostic tonight, blocking
`rmmod nvidia_uvm`. Fix:

```bash
docker update --restart=no open-webui
```

(Or `--restart=unless-stopped` if you still want it to survive a reboot but not
fight a deliberate `docker stop`/`systemctl stop docker` in the future.)
