/* SessionKeys Bluetooth launcher.
 *
 * macOS only lets a program use Bluetooth when the app "responsible" for it
 * declares that it wants Bluetooth. The login helper is run by plain Python,
 * which declares nothing, so macOS silently shows it no devices.
 *
 * This tiny program lives inside "SessionKeys Bluetooth.app", whose
 * Info.plist carries that declaration. It makes the app responsible for
 * itself, then runs the real Python with the same arguments, input and
 * output. The helper starts it in place of Python for the Bluetooth bridge
 * only; everything else (including the Fn-key permission) is unchanged.
 *
 * Built by host/make_ble_app.sh, which passes -DREAL_PYTHON="...".
 */
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
/* Private but long-standing: makes the spawned process its own responsible
 * process instead of inheriting the parent's. */
extern int responsibility_spawnattrs_setdisclaim(posix_spawnattr_t *attrs, int disclaim);

static pid_t child = 0;

static void forward(int sig) {
    if (child > 0) kill(child, sig);
}

int main(int argc, char **argv) {
    if (!getenv("SESSIONKEYS_LAUNCHER_STAGE2")) {
        /* Stage 1: start again, this time responsible for ourselves. */
        char path[PATH_MAX];
        uint32_t size = sizeof path;
        posix_spawnattr_t attrs;
        if (_NSGetExecutablePath(path, &size) != 0) return 126;
        setenv("SESSIONKEYS_LAUNCHER_STAGE2", "1", 1);
        posix_spawnattr_init(&attrs);
        posix_spawnattr_setflags(&attrs, POSIX_SPAWN_SETEXEC);
        responsibility_spawnattrs_setdisclaim(&attrs, 1);
        posix_spawn(NULL, path, NULL, &attrs, argv, environ);
        perror("SessionKeys launcher: restart");
        return 126;
    }

    /* Stage 2: run the real Python as our child and pass its result on. */
    char **args = calloc((size_t)argc + 1, sizeof *args);
    int status = 0;
    if (!args) return 126;
    args[0] = (char *)REAL_PYTHON;
    for (int i = 1; i < argc; i++) args[i] = argv[i];
    unsetenv("SESSIONKEYS_LAUNCHER_STAGE2");
    signal(SIGTERM, forward);
    signal(SIGINT, forward);
    signal(SIGHUP, forward);
    if (posix_spawn(&child, REAL_PYTHON, NULL, NULL, args, environ) != 0) {
        perror("SessionKeys launcher: " REAL_PYTHON);
        return 127;
    }
    while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
    if (WIFSIGNALED(status)) {
        signal(WTERMSIG(status), SIG_DFL);
        kill(getpid(), WTERMSIG(status));   /* so the helper sees the same signal */
        return 128 + WTERMSIG(status);
    }
    return WEXITSTATUS(status);
}
