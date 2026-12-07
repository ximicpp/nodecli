"""On-demand stdio <-> Unix socket bridge for an SSH relay (no daemon)."""

import os
import select
import socket
import sys


def main(path):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(10)
        connection.connect(path)
        connection.settimeout(None)
        incoming = True
        while True:
            ready, _, _ = select.select([connection, 0] if incoming else [connection], [], [])
            if connection in ready:
                chunk = connection.recv(65536)
                if not chunk:
                    return
                view = memoryview(chunk)
                while view:
                    view = view[os.write(1, view):]
            if 0 in ready:
                chunk = os.read(0, 65536)
                if chunk:
                    connection.sendall(chunk)
                else:
                    incoming = False
                    connection.shutdown(socket.SHUT_WR)


if __name__ == "__main__":
    main(sys.argv[1])
