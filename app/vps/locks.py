"""OS releases all locks on close or process exit."""
import os

if os.name != "nt":
    from fcntl import flock, LOCK_EX, LOCK_SH, LOCK_NB, LOCK_UN
else:
    import msvcrt
    LOCK_EX, LOCK_SH, LOCK_NB, LOCK_UN = 1, 2, 4, 8

    def flock(file, mode):
        file.seek(0)
        flag = msvcrt.LK_UNLCK if mode == LOCK_UN else msvcrt.LK_NBLCK if mode & LOCK_NB else msvcrt.LK_LOCK
        try:
            msvcrt.locking(file.fileno(), flag, 1)
        except OSError as exc:
            raise BlockingIOError() from exc
