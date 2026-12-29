"""Deterministic test sharding for CI: `pytest -p pytest_shard --shard 2/3`.

Each test lands in a shard by a stable hash of its node id, so shards stay balanced
without a committed durations file and every xdist worker computes the same split.
"""
import zlib


def pytest_addoption(parser):
    parser.addoption("--shard", default="1/1", help="shard as INDEX/TOTAL, 1-based")


def pytest_collection_modifyitems(config, items):
    index, total = (int(part) for part in config.getoption("--shard").split("/"))
    if not 1 <= index <= total:
        raise ValueError(f"--shard {index}/{total} is out of range")
    keep, drop = [], []
    for item in items:
        bucket = zlib.crc32(item.nodeid.encode()) % total + 1
        (keep if bucket == index else drop).append(item)
    config.hook.pytest_deselected(items=drop)
    items[:] = keep
