// Per-user installer for Windows 11. The overlay is the exact, verified portable ZIP.
// No shell, internet, service, registry changes, elevation or replacement of existing folders.
#define UNICODE
#define _UNICODE
#define COBJMACROS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <bcrypt.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <stdio.h>
#include <wchar.h>
#include "payload.h"

#define TITLE L"LegendPlex Analyzer"
#define COUNT 1024
static WCHAR self[32768], base[COUNT], folder[COUNT], package[COUNT], exe[COUNT], notice[2048];
static WCHAR tar[COUNT], cmd[2 * COUNT], shortcut[COUNT];
static const BYTE expected[] = PAYLOAD_DIGEST;

static BOOL extract_payload(void) {
    HANDLE file = CreateFileW(self, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return FALSE;
    LARGE_INTEGER length;
    HANDLE map = NULL;
    BYTE *data = NULL;
    BOOL ok = FALSE;
    if (!GetFileSizeEx(file, &length) || length.QuadPart <= PAYLOAD_SIZE) goto done;
    map = CreateFileMappingW(file, NULL, PAGE_READONLY, 0, 0, NULL);
    if (!map || !(data = MapViewOfFile(map, FILE_MAP_READ, 0, 0, 0))) goto done;
    BYTE *zip = data + (length.QuadPart - PAYLOAD_SIZE);
    BCRYPT_ALG_HANDLE alg = NULL;
    BYTE actual[32];
    if (BCryptOpenAlgorithmProvider(&alg, BCRYPT_SHA256_ALGORITHM, NULL, 0) != 0) goto done;
    NTSTATUS status = BCryptHash(alg, NULL, 0, zip, PAYLOAD_SIZE, actual, sizeof actual);
    BCryptCloseAlgorithmProvider(alg, 0);
    if (status || memcmp(expected, actual, sizeof actual)) goto done;
    HANDLE out = CreateFileW(package, GENERIC_WRITE, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
    if (out == INVALID_HANDLE_VALUE) goto done;
    DWORD written = 0;
    ok = WriteFile(out, zip, PAYLOAD_SIZE, &written, NULL) && written == PAYLOAD_SIZE;
    CloseHandle(out);
done:
    if (data) UnmapViewOfFile(data);
    if (map) CloseHandle(map);
    CloseHandle(file);
    return ok;
}

static BOOL start_menu(void) {
    IShellLinkW *link = NULL;
    IPersistFile *persist = NULL;
    BOOL ok = FALSE;
    if (FAILED(SHGetFolderPathW(NULL, CSIDL_PROGRAMS | CSIDL_FLAG_CREATE, NULL, SHGFP_TYPE_CURRENT, shortcut)))
        return FALSE;
    wcscat(shortcut, L"\\" TITLE L".lnk");
    if (FAILED(CoInitializeEx(NULL, COINIT_APARTMENTTHREADED))) return FALSE;
    if (SUCCEEDED(CoCreateInstance(&CLSID_ShellLink, NULL, CLSCTX_INPROC_SERVER, &IID_IShellLinkW, (void **)&link))) {
        if (SUCCEEDED(IShellLinkW_SetPath(link, exe)) &&
            SUCCEEDED(IShellLinkW_SetWorkingDirectory(link, folder)) &&
            SUCCEEDED(IShellLinkW_QueryInterface(link, &IID_IPersistFile, (void **)&persist))) {
            ok = SUCCEEDED(IPersistFile_Save(persist, shortcut, TRUE));
            IPersistFile_Release(persist);
        }
        IShellLinkW_Release(link);
    }
    CoUninitialize();
    return ok;
}

static BOOL unpack(void) {
    STARTUPINFOW si = { .cb = sizeof(si) };
    PROCESS_INFORMATION pi = {0};
    // The executable path is absolute. Both extraction arguments are constants.
    swprintf(cmd, 2 * COUNT, L"\"%ls\" -xf package.zip", tar);
    if (!CreateProcessW(tar, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, folder, &si, &pi)) return FALSE;
    CloseHandle(pi.hThread);
    MSG msg;
    while (MsgWaitForMultipleObjects(1, &pi.hProcess, FALSE, INFINITE, QS_ALLINPUT) == WAIT_OBJECT_0 + 1) {
        while (PeekMessageW(&msg, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    DWORD result = 1;
    GetExitCodeProcess(pi.hProcess, &result);
    CloseHandle(pi.hProcess);
    return result == 0 && GetFileAttributesW(exe) != INVALID_FILE_ATTRIBUTES;
}

int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR args, int show) {
    DWORD n = GetModuleFileNameW(NULL, self, 32768);
    UINT m = GetSystemDirectoryW(tar, COUNT);
    if (!n || n >= 32768 || !m || m >= COUNT - 10 ||
        FAILED(SHGetFolderPathW(NULL, CSIDL_LOCAL_APPDATA, NULL, SHGFP_TYPE_CURRENT, base))) goto error;
    wcscat(tar, L"\\tar.exe");
    wcscat(base, L"\\Programs");
    swprintf(folder, COUNT, L"%ls\\LPA-" RELEASE_LABEL, base);
    swprintf(exe, COUNT, L"%ls\\" TITLE L"\\" TITLE L".exe", folder);
    swprintf(package, COUNT, L"%ls\\package.zip", folder);
    swprintf(notice, 2048, L"Install " TITLE L" for your account and add a Start menu shortcut?\n\n%ls", folder);
    if (MessageBoxW(NULL, notice, TITLE, MB_OKCANCEL | MB_ICONQUESTION) != IDOK) return 0;
    if (!CreateDirectoryW(base, NULL) && GetLastError() != ERROR_ALREADY_EXISTS) goto error;
    if (!CreateDirectoryW(folder, NULL)) {
        if (GetLastError() != ERROR_ALREADY_EXISTS) goto error;
        swprintf(notice, 2048, L"This folder already exists. To reinstall, first move it aside.\n\n%ls", folder);
        MessageBoxW(NULL, notice, TITLE, MB_ICONINFORMATION);
        return 1;
    }
    HWND wait = CreateWindowExW(WS_EX_TOPMOST, L"STATIC", L"Installing LegendPlex Analyzer...",
        WS_VISIBLE | WS_POPUP | WS_BORDER | SS_CENTER | SS_CENTERIMAGE,
        (GetSystemMetrics(SM_CXSCREEN)-440)/2, (GetSystemMetrics(SM_CYSCREEN)-90)/2,
        440, 90, NULL, NULL, inst, NULL);
    if (wait) UpdateWindow(wait);
    BOOL ok = extract_payload() && unpack();
    if (wait) DestroyWindow(wait);
    DeleteFileW(package);
    if (!ok) goto error;
    if (start_menu())
        MessageBoxW(NULL, L"Installation complete. Choose LegendPlex Analyzer from the Start menu.", TITLE, MB_ICONINFORMATION);
    else {
        swprintf(notice, 2048, L"The app was installed, but Windows could not add the shortcut. Open this file:\n\n%ls", exe);
        MessageBoxW(NULL, notice, TITLE, MB_ICONINFORMATION);
    }
    return 0;
error:
    swprintf(notice, 2048, L"Installation failed. Use the portable ZIP or ask the lab for help. "
        L"Check for an incomplete installation here:\n\n%ls", folder);
    MessageBoxW(NULL, notice, TITLE, MB_ICONERROR);
    return 1;
}
