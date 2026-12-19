/* Collegio-Setup.exe: pakt het installatiescript en de programmabestanden uit naar een tijdelijke map
   en start het installatievenster (install.ps1). Geen beheerdersrechten nodig. GPL-3.0-or-later. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <stdio.h>

static int schrijf_bron(int id, const wchar_t *pad) {
    HRSRC r = FindResourceW(NULL, MAKEINTRESOURCEW(id), (LPCWSTR)RT_RCDATA);
    if (!r) return 0;
    HGLOBAL g = LoadResource(NULL, r);
    DWORD n = SizeofResource(NULL, r);
    const void *data = LockResource(g);
    HANDLE h = CreateFileW(pad, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    DWORD geschreven = 0;
    BOOL ok = WriteFile(h, data, n, &geschreven, NULL);
    CloseHandle(h);
    return ok && geschreven == n;
}

int WINAPI wWinMain(HINSTANCE a, HINSTANCE b, PWSTR c, int d) {
    (void)a; (void)b; (void)c; (void)d;
    wchar_t tmp[MAX_PATH], map[MAX_PATH], ps1[MAX_PATH], zip[MAX_PATH], cmd[4 * MAX_PATH], sys[MAX_PATH], psexe[MAX_PATH];
    GetTempPathW(MAX_PATH, tmp);
    swprintf(map, MAX_PATH, L"%scollegio-setup-%lu", tmp, (unsigned long)GetTickCount());
    CreateDirectoryW(map, NULL);
    swprintf(ps1, MAX_PATH, L"%s\\install.ps1", map);
    swprintf(zip, MAX_PATH, L"%s\\collegio.zip", map);
    if (!schrijf_bron(101, ps1) || !schrijf_bron(102, zip)) {
        MessageBoxW(NULL, L"Collegio-Setup kon zijn bestanden niet uitpakken. Is er genoeg ruimte vrij?", L"Collegio installeren", MB_ICONERROR);
        return 1;
    }
    GetSystemDirectoryW(sys, MAX_PATH);
    swprintf(psexe, MAX_PATH, L"%s\\WindowsPowerShell\\v1.0\\powershell.exe", sys);
    swprintf(cmd, 4 * MAX_PATH, L"\"%s\" -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File \"%s\" -Zip \"%s\"", psexe, ps1, zip);
    STARTUPINFOW si = { sizeof si };
    PROCESS_INFORMATION pi;
    if (!CreateProcessW(psexe, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, map, &si, &pi)) {
        MessageBoxW(NULL, L"Windows PowerShell kon niet worden gestart.", L"Collegio installeren", MB_ICONERROR);
        return 1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 0; GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
    DeleteFileW(ps1); DeleteFileW(zip); RemoveDirectoryW(map);
    return (int)code;
}
