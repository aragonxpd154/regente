# Compila a wsnmp32.dll livre (32 bits) com o mingw-w64.
#   sudo apt install gcc-mingw-w64-i686
#   make
CC      = i686-w64-mingw32-gcc
CFLAGS  = -O2 -Wall -Wextra -Wno-unused-parameter -Wno-cast-function-type
LDFLAGS = -shared -static-libgcc -Wl,--enable-stdcall-fixup -s

all: wsnmp32.dll snmptest.exe

wsnmp32.dll: wsnmp32.c wsnmp32.def
	$(CC) $(CFLAGS) -o $@ wsnmp32.c wsnmp32.def $(LDFLAGS) -lws2_32

snmptest.exe: test/snmptest.c
	$(CC) $(CFLAGS) -o $@ test/snmptest.c -static-libgcc -s

clean:
	rm -f wsnmp32.dll snmptest.exe

.PHONY: all clean
