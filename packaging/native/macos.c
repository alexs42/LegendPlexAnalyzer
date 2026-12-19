#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

// Resolve relative to this executable, including when macOS translocates the app.
int main(int argc, char **argv) {
    char raw[PATH_MAX], base[PATH_MAX], python[PATH_MAX], script[PATH_MAX];
    uint32_t n = sizeof(raw);
    int test = argc == 2 && !strcmp(argv[1], "--selftest");
    if (!_NSGetExecutablePath(raw, &n) && realpath(raw, base)) {
        char *slash = strrchr(base, '/');
        if (!slash) return 1;
        *slash = 0;
        if (snprintf(python, sizeof(python), "%s/../Resources/runtime/bin/python3.12", base) < PATH_MAX &&
            snprintf(script, sizeof(script), "%s/../Resources/desktop/launcher.py", base) < PATH_MAX &&
            !access(script, R_OK)) {
            char *args[] = {python, "-I", "-B", script, test ? "--selftest" : NULL, NULL};
            execv(python, args);
        }
    }
    if (!test) execl("/usr/bin/osascript", "osascript", "-e",
        "display alert \"LegendPlex Analyzer\" message \"Some program files could not be opened. "
        "Extract the entire ZIP again.\" as critical", (char *)NULL);
    return 1;
}
