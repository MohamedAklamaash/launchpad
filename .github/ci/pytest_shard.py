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
