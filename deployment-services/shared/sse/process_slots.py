import threading


class ProcessStreamSlots:
    def __init__(self):
        self._lock = threading.Lock()
        self._open = 0

    @property
    def open(self) -> int:
        return self._open

    def try_acquire(self, limit: int) -> bool:
        with self._lock:
            if self._open >= limit:
                return False
            self._open += 1
            return True

    def release(self) -> None:
        with self._lock:
            self._open = max(0, self._open - 1)


STREAM_SLOTS = ProcessStreamSlots()


class SlotReleasingStream:
    def __init__(self, iterable, release):
        self._iterator = iter(iterable)
        self._release = release
        self._released = False

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._iterator)

    def close(self):
        try:
            close = getattr(self._iterator, "close", None)
            if close is not None:
                close()
        finally:
            if not self._released:
                self._released = True
                self._release()


def default_stream_cap(threads: int) -> int:
    return max(1, threads - max(4, threads // 4))
