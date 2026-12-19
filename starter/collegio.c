/* Collegio.exe: start Collegio als eigen programma (eigen naam in Taakbeheer, eigen icoon in de taakbalk).
   Laadt python3XY.dll uit de Python-installatie van de venv (pyvenv.cfg) en draait studiehulp.app.
   Lukt dat niet, dan start hij studiehulp-app.exe zoals vroeger. Staat in .venv\Scripts. */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <shellapi.h>
#include <stdio.h>
#include <wchar.h>

typedef int (*PyMainFn)(int, wchar_t **);

static void trim(wchar_t *s) {
    wchar_t *e = s + wcslen(s);
    while (e > s && (e[-1] == L'\n' || e[-1] == L'\r' || e[-1] == L' ' || e[-1] == L'\t')) *--e = 0;
}

static int terugval(const wchar_t *scripts, const wchar_t *args, const wchar_t *reden) {
    wchar_t oud[MAX_PATH * 2];
    swprintf(oud, MAX_PATH * 2, L"%ls\\studiehulp-app.exe", scripts);
    SetEnvironmentVariableW(L"COLLEGIO_TERUGVAL", L"1");   /* niet opnieuw naar Collegio.exe doorsturen */
    if (GetFileAttributesW(oud) != INVALID_FILE_ATTRIBUTES &&
        (INT_PTR)ShellExecuteW(NULL, L"open", oud, args, NULL, SW_SHOWNORMAL) > 32)
        return 0;
    MessageBoxW(NULL, reden, L"Collegio", MB_ICONERROR);
    return 1;
}

int WINAPI wWinMain(HINSTANCE h, HINSTANCE p, LPWSTR cmd, int toon) {
    (void)h; (void)p; (void)toon;
    wchar_t exe[MAX_PATH], scripts[MAX_PATH], venv[MAX_PATH], cfg[MAX_PATH], home[MAX_PATH] = {0}, versie[64] = {0};
    GetModuleFileNameW(NULL, exe, MAX_PATH);
    wcscpy(scripts, exe); wchar_t *z = wcsrchr(scripts, L'\\'); if (z) *z = 0;
    wcscpy(venv, scripts); z = wcsrchr(venv, L'\\'); if (z) *z = 0;
    swprintf(cfg, MAX_PATH, L"%ls\\pyvenv.cfg", venv);

    /* Geen vaste AppUserModelID: Windows herkent Collegio aan Collegio.exe, net als een vastgemaakte snelkoppeling. */

    FILE *fp = _wfopen(cfg, L"r, ccs=UTF-8");
    if (!fp) return terugval(scripts, cmd, L"pyvenv.cfg niet gevonden. Draai Bijwerken.bat.");
    wchar_t regel[1024];
    while (fgetws(regel, 1024, fp)) {
        wchar_t *is = wcschr(regel, L'='); if (!is) continue;
        *is = 0; wchar_t *sleutel = regel, *waarde = is + 1;
        trim(sleutel); while (*waarde == L' ') waarde++; trim(waarde);
        if (!wcscmp(sleutel, L"home")) wcsncpy(home, waarde, MAX_PATH - 1);
        else if (!wcscmp(sleutel, L"version") || !wcscmp(sleutel, L"version_info")) wcsncpy(versie, waarde, 63);
    }
    fclose(fp);
    int hoofd = 0, sub = 0;
    if (!home[0] || swscanf(versie, L"%d.%d", &hoofd, &sub) != 2) return terugval(scripts, cmd, L"pyvenv.cfg is onvolledig.");

    wchar_t dll[MAX_PATH];
    swprintf(dll, MAX_PATH, L"%ls\\python%d%d.dll", home, hoofd, sub);
    SetDllDirectoryW(home);
    HMODULE py = LoadLibraryExW(dll, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);
    if (!py) return terugval(scripts, cmd, L"Python kon niet geladen worden.");
    PyMainFn py_main = (PyMainFn)(void (*)(void))GetProcAddress(py, "Py_Main");
    if (!py_main) return terugval(scripts, cmd, L"Python kon niet gestart worden.");

    SetEnvironmentVariableW(L"PYTHONHOME", home);
    SetEnvironmentVariableW(L"PYTHONPATH", NULL);
    SetEnvironmentVariableW(L"COLLEGIO_STARTER", exe);

    static wchar_t code[4096];
    swprintf(code, 4096,
        L"import sys, os, site\n"
        L"v = os.path.dirname(os.path.dirname(os.environ['COLLEGIO_STARTER']))\n"
        L"sys.prefix = sys.exec_prefix = v\n"
        L"site.addsitedir(os.path.join(v, 'Lib', 'site-packages'))\n"
        L"sys.path.insert(0, os.path.dirname(v))\n"
        L"sys.executable = sys._base_executable = os.path.join(v, 'Scripts', 'pythonw.exe')\n"
        L"from studiehulp.app import main\n"
        L"main()\n");

    int n = 0;
    wchar_t **args = CommandLineToArgvW(GetCommandLineW(), &n);
    wchar_t **argv = (wchar_t **)calloc((size_t)n + 4, sizeof(wchar_t *));
    int k = 0;
    argv[k++] = exe;
    argv[k++] = L"-c";
    argv[k++] = code;
    for (int i = 1; i < n; i++) argv[k++] = args[i];
    DWORD begin = GetTickCount();
    int r = py_main(k, argv);
    if (r != 0 && GetTickCount() - begin < 20000)   /* meteen mislukt (bijv. ontbrekend onderdeel): de oude manier */
        return terugval(scripts, cmd, L"Collegio kon niet starten. Draai Bijwerken.bat.");
    return r;
}
