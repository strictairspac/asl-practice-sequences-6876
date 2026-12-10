"""实测交班簿在「两班各两位老师同时查阅」下的第 95 百分位耗时。

用法：python3 benchmarks/handover_latency.py
"""
import statistics
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.handover.service import HandoverService


def main():
    tmp = tempfile.TemporaryDirectory(prefix="handover-bench-")
    service = HandoverService(Path(tmp.name) / "handover.sqlite3")
    service.seed_evening()

    # 预热，避开首次建连与 WAL 初始化的一次性开销。
    for _ in range(100):
        service.report()

    iterations = 2000

    def one_read(_):
        start = time.perf_counter()
        service.report()
        return (time.perf_counter() - start) * 1000.0  # 毫秒

    # 4 个并发读者 = 每间教室两位老师同时查阅。
    with ThreadPoolExecutor(max_workers=4) as pool:
        samples = list(pool.map(one_read, range(iterations)))

    samples.sort()
    p95 = samples[round(0.95 * len(samples)) - 1]
    print(f"样本数={len(samples)}")
    print(f"平均={statistics.mean(samples):.4f} ms")
    print(f"中位={statistics.median(samples):.4f} ms")
    print(f"P95 ={p95:.4f} ms（上限 250 ms）")
    print(f"最大={max(samples):.4f} ms")
    assert p95 < 250, "P95 超过 250ms 上限"
    print("PASS: 第 95 百分位耗时低于 250 毫秒")


if __name__ == "__main__":
    main()
