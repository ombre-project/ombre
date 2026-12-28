# Another time of day for the programs that the checks start. Blocks of testnet that are dated before its launch
# (LAUNCH_TIMESTAMP) are refused, and a node takes none that lies more than ten minutes ahead of its clock. So as long
# as the launch lies ahead, a check that mines on a private testnet needs a clock that is ahead, too; and the launch
# itself can be tried on any day. A small library does it, which the C compiler makes and LD_PRELOAD loads before the C
# library. The programs' other clocks and the machine's stay as they are. For Linux. Standard library only; needs Python
# 3.15 or newer.
import atexit, math, os, re, shutil, subprocess, sys, tempfile, time

DAY = 24 * 60 * 60
LOADED = "OMBRE_TEST_CLOCK"  # the folder of the library, for a program that has started itself again
AHEAD = "OMBRE_TEST_CLOCK_AHEAD"  # seconds
LIBRARY = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <pthread.h>
#include <semaphore.h>
#include <stdlib.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

static long ahead(void)
{
  static long seconds;
  static int known;
  if (!known)
  {
    const char *text = getenv("OMBRE_TEST_CLOCK_AHEAD");
    seconds = text ? atol(text) : 0;
    known = 1;
  }
  return seconds;
}

int clock_gettime(clockid_t clock, struct timespec *now)
{
  const int failed = syscall(SYS_clock_gettime, clock, now);
  if (!failed && (clock == CLOCK_REALTIME || clock == CLOCK_REALTIME_COARSE))
    now->tv_sec += ahead();
  return failed;
}

time_t time(time_t *seconds)
{
  struct timespec now;
  clock_gettime(CLOCK_REALTIME, &now);
  if (seconds)
    *seconds = now.tv_sec;
  return now.tv_sec;
}

int gettimeofday(struct timeval *restrict now, void *restrict zone)
{
  struct timespec exact;
  clock_gettime(CLOCK_REALTIME, &exact);
  now->tv_sec = exact.tv_sec;
  now->tv_usec = exact.tv_nsec / 1000;
  return 0;
}

/* The kernel knows nothing of all this. So whoever waits until a certain time has to wait until the real one. A time of
   the clock that counts from the machine's start is a much smaller number, and stays. */
static struct timespec real(const struct timespec *until)
{
  struct timespec time = *until;
  if (time.tv_sec > 1000000000)
    time.tv_sec -= ahead();
  return time;
}

int sem_timedwait(sem_t *restrict semaphore, const struct timespec *restrict until)
{
  int (*const wait)(sem_t*, const struct timespec*) = dlsym(RTLD_NEXT, "sem_timedwait");
  const struct timespec time = real(until);
  return wait(semaphore, &time);
}

int pthread_cond_timedwait(pthread_cond_t *restrict condition, pthread_mutex_t *restrict mutex, const struct timespec *restrict until)
{
  int (*const wait)(pthread_cond_t*, pthread_mutex_t*, const struct timespec*) = dlsym(RTLD_NEXT, "pthread_cond_timedwait");
  const struct timespec time = real(until);
  return wait(condition, mutex, &time);
}

int pthread_cond_clockwait(pthread_cond_t *restrict condition, pthread_mutex_t *restrict mutex, clockid_t clock, const struct timespec *restrict until)
{
  int (*const wait)(pthread_cond_t*, pthread_mutex_t*, clockid_t, const struct timespec*) = dlsym(RTLD_NEXT, "pthread_cond_clockwait");
  if (clock == CLOCK_REALTIME)
  {
    const struct timespec time = real(until);
    return wait(condition, mutex, clock, &time);
  }
  return wait(condition, mutex, clock, until);
}
"""
folder = None


def get_launch(network="testnet"):
    """The launch time of a network, from the source."""
    with open("src/cryptonote_config.h", encoding="utf-8") as f:
        config = f.read()
    if network != "mainnet":
        config = config[config.index(f"\n  namespace {network}\n") :]
    return int(re.search(r"LAUNCH_TIMESTAMP = (\d+);", config)[1])


def environment(start):
    """What the environment of a program needs besides, so that its clock shows `start` now, or a second more."""
    global folder
    if not folder:
        folder = tempfile.mkdtemp(prefix="ombre-clock-")
        atexit.register(shutil.rmtree, folder, True)
        subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-xc", "-", "-o", f"{folder}/clock.so", "-ldl"], input=LIBRARY, text=True, check=True)
    others = [name for name in os.environ.get("LD_PRELOAD", "").replace(":", " ").split() if not name.endswith("/clock.so")]
    ahead = math.ceil(start - time.time()) + int(os.environ.get(AHEAD, 0))
    return {"LD_PRELOAD": ":".join([f"{folder}/clock.so", *others]), LOADED: folder, AHEAD: str(ahead)}


def after_launch():
    """For the first lines of a check. If testnet's launch lies ahead, the check starts again and has a clock that shows
    the day after it, and so do all programs that the check starts. From that day on nothing happens here."""
    start = get_launch() + DAY
    if loaded := os.environ.get(LOADED):
        atexit.register(shutil.rmtree, loaded, True)
    if time.time() >= start:
        return
    if loaded:
        sys.exit("the clock of this Python cannot be moved: LD_PRELOAD does not work here")
    print(time.strftime("      (testnet starts on %Y-%m-%d %H:%M UTC, so the clock of this check is ahead)", time.gmtime(start - DAY)), flush=True)
    os.execve(sys.executable, [sys.executable, *sys.orig_argv[1:]], {**os.environ, **environment(start)})
