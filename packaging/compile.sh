set -eu
cd src
x86_64-w64-mingw32-windres --preprocessor=x86_64-w64-mingw32-gcc-posix --preprocessor-arg=-E --preprocessor-arg=-xc --preprocessor-arg=-DRC_INVOKED Mimovira.rc -O coff -o ../resource.o
x86_64-w64-mingw32-gcc-posix -Wall -Wextra -Werror -Os -municode -mwindows -s -static -Wl,--no-insert-timestamp,--dynamicbase,--nxcompat,--high-entropy-va launcher.c ../resource.o -o ../dist/Mimovira/Mimovira.exe
objdump -p ../dist/Mimovira/Mimovira.exe |grep 'DLL Name'
