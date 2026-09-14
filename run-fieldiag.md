# Running NVIDIA DGX Spark Field Diagnostics

Official NVIDIA hardware diagnostic suite (GPU stress, C2C stress, CPU stress x2,
power stress, thermal stress, SSD stress, memory stress). Requires root and takes
a while (GPU stress alone is a 30-minute test phase; total suite is longer with
CPU/power/thermal/SSD/memory phases on top).

**Before running:** close/stop anything else using the GPU. vLLM is currently up
and serving — stop it first so nothing competes with the diagnostic:

```bash
docker stop vllm_node
```

**Run the diagnostic** (from this machine, in its own terminal you can leave
running — do not run this over a connection that might drop):

```bash
cd /opt/nvidia/dgx-spark-fieldiag
sudo ./partnerdiag --field
```

A PASS/FAIL/RETEST banner appears when it finishes. Do NOT Ctrl+C to interrupt —
per NVIDIA's own guide, interrupting requires a full power cycle before you can
run it again cleanly.

**After it finishes**, logs are saved under the fieldiag directory — send me the
output/log path shown at the end and I'll help interpret PASS/FAIL/RETEST results,
particularly the GpuStress, PowerStress, and ThermalStress sections given tonight's
unexpected shutdown.
