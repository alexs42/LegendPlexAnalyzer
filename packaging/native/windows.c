#define UNICODE
#define _UNICODE
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

#define TITLE L"LegendPlex Analyzer"
#define SIZE 32768
static WCHAR root[SIZE], python[SIZE], args[SIZE];

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR line, int show) {
    int argc;
    WCHAR **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    BOOL test = argv && argc == 2 && !wcscmp(argv[1], L"--selftest");
    if (argv) LocalFree(argv);
    DWORD n = GetModuleFileNameW(NULL, root, SIZE);
    if (!n || n >= SIZE / 2 - 100 || !wcsrchr(root, L'\\')) goto error;
    *wcsrchr(root, L'\\') = 0;
    swprintf(python, SIZE, L"%ls\\runtime\\pythonw.exe", root);
    swprintf(args, SIZE, L"\"%ls\" -I -B \"%ls\\desktop\\launcher.py\"%ls",
             python, root, test ? L" --selftest" : L"");
    STARTUPINFOW si = { .cb = sizeof(si) };
    PROCESS_INFORMATION pi = {0};
    if (!CreateProcessW(python, args, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, root, &si, &pi))
        goto error;
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    if (code > 1 && !test) goto error;
    return code ? 1 : 0;
error:
    if (!test) MessageBoxW(NULL, L"Some program files could not be opened. Extract the entire ZIP "
        L"to a new folder and try again.", TITLE, MB_ICONERROR);
    return 1;
}
