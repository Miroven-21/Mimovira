#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <wchar.h>
#include <stdlib.h>

typedef int (__cdecl *PythonMain)(int, wchar_t **);
static wchar_t exe[32768], path[32768];
static int fail(const wchar_t *message) {
    MessageBoxW(NULL, message, L"Mimovira", MB_OK | MB_ICONERROR);
    return 1;
}
int wmain(int argc, wchar_t **argv) {
    DWORD n=GetModuleFileNameW(NULL,exe,32768);
    if (!n || n>=32650 || !wcsrchr(exe,L'\\')) return fail(L"Move Mimovira to a shorter path.");
    wcscpy(path,exe);
    wchar_t *suffix=wcsrchr(path,L'\\')+1;
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS))
        return fail(L"Windows 10 or newer is required.");
    wcscpy(suffix,L"_runtime");
    if (!AddDllDirectory(path)) return fail(L"Install again or extract the entire ZIP folder first.");
    wcscpy(suffix,L"_runtime\\DLLs");
    if (!AddDllDirectory(path)) return fail(L"The runtime is incomplete. Extract the entire ZIP folder.");
    wcscpy(suffix,L"_runtime\\tcl\\tcl8.6");
    SetEnvironmentVariableW(L"TCL_LIBRARY",path);
    wcscpy(suffix,L"_runtime\\tcl\\tk8.6");
    SetEnvironmentVariableW(L"TK_LIBRARY",path);
    SetEnvironmentVariableW(L"TCLLIBPATH",NULL);
    wcscpy(suffix,L"_runtime\\python312.dll");
    HMODULE dll=LoadLibraryExW(path,NULL,LOAD_LIBRARY_SEARCH_DEFAULT_DIRS | LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR);
    PythonMain run=dll ? (PythonMain)(void*)GetProcAddress(dll,"Py_Main") : NULL;
    if (!run) return fail(L"The bundled runtime could not load. Reinstall Mimovira or extract all files.");
    wchar_t **args=calloc((size_t)argc+6,sizeof(*args));
    if (!args) return fail(L"Insufficient memory.");
    args[0]=exe; args[1]=L"-I"; args[2]=L"-B"; args[3]=L"-S"; args[4]=L"-c";
    args[5]=L"import sys,runpy;sys.frozen=True;runpy.run_module('desktop',run_name='__main__')";
    for (int i=1;i<argc;++i) args[i+5]=argv[i];
    int status=run(argc+5,args);
    free(args);
    if(status && status!=3) return fail(L"Mimovira could not start. Check that all files are present and the folder is writable.");
    return status;
}
