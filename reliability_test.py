import csv
import os
import subprocess
import time
import urllib.request
from datetime import datetime, timezone

BACKEND_URL = "http://localhost:5000/"
FRONTEND_URL = "http://localhost:8080/"
POLL_INTERVAL = 0.5  # seconds
TEST_DURATION = 45   # total seconds
INJECT_FAULT_AT = 10 # kill backend container at t=10s

def get_backend_container():
    out = subprocess.check_output(["docker", "ps", "--format", "{{.Names}}"], text=True)
    for name in out.splitlines():
        if "backend" in name.lower():
            return name.strip()
    raise RuntimeError("Backend container not found! Ensure docker compose is up.")

def check_endpoint(url):
    try:
        with urllib.request.urlopen(url, timeout=1.5) as resp:
            return resp.status
    except Exception:
        return 0

def main():
    container_name = get_backend_container()
    print(f"Target container: {container_name}")
    print(f"Starting {TEST_DURATION}s reliability test (fault injection at {INJECT_FAULT_AT}s)...")

    os.makedirs("experiment_data", exist_ok=True)
    log_file = "experiment_data/reliability_timeline.csv"

    start_time = time.time()
    fault_injected = False
    failure_detected_time = None
    recovery_time = None
    total_checks = 0
    successful_checks = 0

    with open(log_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["elapsed_sec", "timestamp_utc", "backend_status", "frontend_status", "event"])

        while (time.time() - start_time) < TEST_DURATION:
            elapsed = round(time.time() - start_time, 2)
            event = "normal"

            # Inject sudden crash at t = 10s
            if elapsed >= INJECT_FAULT_AT and not fault_injected:
                print(f"\n[{elapsed}s] INJECTING FAULT: Killing {container_name}...")
                subprocess.run(["docker", "kill", container_name], stdout=subprocess.DEVNULL)
                fault_injected = True
                fault_time = time.time()
                event = "fault_injected_docker_kill"

            be_status = check_endpoint(BACKEND_URL)
            fe_status = check_endpoint(FRONTEND_URL)
            total_checks += 1
            if be_status != 0:
                successful_checks += 1

            # Detect outage
            if fault_injected and be_status == 0 and failure_detected_time is None:
                failure_detected_time = time.time()
                event = "outage_detected"
                print(f"[{elapsed}s] OUTAGE DETECTED (MTTD: {round(failure_detected_time - fault_time, 2)}s)")

            # Detect recovery (either via Docker restart policy or manual/agent restart)
            if failure_detected_time is not None and be_status != 0 and recovery_time is None:
                recovery_time = time.time()
                event = "service_recovered"
                print(f"[{elapsed}s] SERVICE RECOVERED (MTTR: {round(recovery_time - fault_time, 2)}s)")

            writer.writerow([elapsed, datetime.now(timezone.utc).isoformat(), be_status, fe_status, event])
            time.sleep(POLL_INTERVAL)

    availability = round((successful_checks / total_checks) * 100, 2)
    mttd = round(failure_detected_time - fault_time, 2) if failure_detected_time else "N/A"
    mttr = round(recovery_time - fault_time, 2) if recovery_time else "Not auto-restarted (check restart policy)"

    print("\n--- RELIABILITY TEST SUMMARY ---")
    print(f"Total Health Polls : {total_checks}")
    print(f"Availability (%)   : {availability}%")
    print(f"MTTD (Detection)   : {mttd}s")
    print(f"MTTR (Recovery)    : {mttr}")
    print(f"Timeline saved to  : {log_file}")

if __name__ == "__main__":
    main()