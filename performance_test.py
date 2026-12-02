import concurrent.futures
import csv
import os
import statistics
import subprocess
import threading
import time
import urllib.request
from datetime import datetime, timezone

ENDPOINTS = {
    "frontend": "http://localhost:8080/",
    "backend": "http://localhost:5000/",
}
LOAD_LEVELS = [50, 200, 500]  # Concurrent virtual users
REQUESTS_PER_USER = 5          # Total requests per level = users * 5

stop_monitoring = False
resource_samples = []


def monitor_docker_stats():
    """Polls docker stats in the background during load tests."""
    while not stop_monitoring:
        try:
            out = subprocess.check_output(
                ["docker", "stats", "--no-stream", "--format", "{{.Name}},{{.CPUPerc}},{{.MemUsage}}"],
                text=True,
                timeout=3,
            )
            for line in out.strip().splitlines():
                parts = line.split(",")
                if len(parts) == 3:
                    name, cpu_str, mem_str = parts
                    cpu_val = float(cpu_str.replace("%", "").strip() or 0)
                    mem_used = mem_str.split("/")[0].strip()
                    if "GiB" in mem_used:
                        mem_mb = float(mem_used.replace("GiB", "").strip()) * 1024
                    elif "MiB" in mem_used:
                        mem_mb = float(mem_used.replace("MiB", "").strip())
                    else:
                        mem_mb = 0.0
                    resource_samples.append((name.strip(), cpu_val, mem_mb))
        except Exception:
            pass
        time.sleep(1)


def send_request(url):
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            resp.read()
            latency_ms = (time.perf_counter() - start) * 1000
            return resp.status, latency_ms
    except Exception:
        latency_ms = (time.perf_counter() - start) * 1000
        return 0, latency_ms


def run_load_level(target_name, url, concurrency):
    global stop_monitoring, resource_samples
    total_requests = concurrency * REQUESTS_PER_USER
    latencies = []
    success_count = 0

    resource_samples = []
    stop_monitoring = False
    monitor_thread = threading.Thread(target=monitor_docker_stats, daemon=True)
    monitor_thread.start()

    test_start = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(send_request, url) for _ in range(total_requests)]
        for fut in concurrent.futures.as_completed(futures):
            status, lat = fut.result()
            latencies.append(lat)
            if 200 <= status < 400:
                success_count += 1
    total_duration = time.perf_counter() - test_start

    stop_monitoring = True
    monitor_thread.join(timeout=2)

    latencies.sort()
    avg_lat = round(statistics.mean(latencies), 2)
    p50_lat = round(latencies[int(len(latencies) * 0.50)], 2)
    p95_lat = round(latencies[int(len(latencies) * 0.95) - 1], 2)
    p99_lat = round(latencies[int(len(latencies) * 0.99) - 1], 2)
    rps = round(total_requests / total_duration, 2)
    success_rate = round((success_count / total_requests) * 100, 2)

    target_samples = [s for s in resource_samples if target_name in s[0].lower()]
    avg_cpu = round(statistics.mean([s[1] for s in target_samples]), 2) if target_samples else 0.0
    avg_mem = round(statistics.mean([s[2] for s in target_samples]), 2) if target_samples else 0.0

    return {
        "target": target_name,
        "concurrent_users": concurrency,
        "total_requests": total_requests,
        "throughput_rps": rps,
        "avg_latency_ms": avg_lat,
        "p50_latency_ms": p50_lat,
        "p95_latency_ms": p95_lat,
        "p99_latency_ms": p99_lat,
        "success_rate_pct": success_rate,
        "avg_cpu_pct": avg_cpu,
        "avg_memory_mb": avg_mem,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }


def main():
    os.makedirs("experiment_data", exist_ok=True)
    csv_path = "experiment_data/performance_metrics.csv"
    fieldnames = [
        "target", "concurrent_users", "total_requests", "throughput_rps",
        "avg_latency_ms", "p50_latency_ms", "p95_latency_ms", "p99_latency_ms",
        "success_rate_pct", "avg_cpu_pct", "avg_memory_mb", "timestamp_utc",
    ]

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()

        for target_name, url in ENDPOINTS.items():
            for users in LOAD_LEVELS:
                print(f"Testing {target_name} with {users} concurrent users...")
                result = run_load_level(target_name, url, users)
                writer.writerow(result)
                print(
                    f"  -> RPS: {result['throughput_rps']} | Avg: {result['avg_latency_ms']}ms | "
                    f"p95: {result['p95_latency_ms']}ms | CPU: {result['avg_cpu_pct']}% | RAM: {result['avg_memory_mb']}MB"
                )
                time.sleep(2)

    print(f"\nPerformance results saved to {csv_path}")


if __name__ == "__main__":
    main()