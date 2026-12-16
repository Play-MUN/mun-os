"""One save socket per running game. The launcher's selector owns all callbacks."""

import selectors
import socket
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from launch_frames import FrameTooLarge, LineReader, encode_line

SAVE_CLIENTS_MAX = 8
Message = dict[str, Any]
Reply = Callable[[Message], None]
Dispatch = Callable[[str, Message, Reply], bool]


@dataclass
class _Client:
    reader: LineReader
    deadline: float
    asked: bool = False


class SaveGate:
    """Accept one request per connection and keep it open until its reply.

    Dispatch returns false if it could not handle the request. A successful
    dispatch may reply later, even after the game has closed its socket.
    """

    def __init__(
        self,
        selector: selectors.BaseSelector,
        listen: Callable[[str], socket.socket],
        dispatch: Dispatch,
        *,
        line_limit: int,
        request_timeout: float,
    ) -> None:
        self.selector = selector
        self.listen = listen
        self.dispatch = dispatch
        self.line_limit = line_limit
        self.request_timeout = request_timeout
        self.clients: dict[socket.socket, _Client] = {}
        self.listener: Optional[socket.socket] = None
        self.sid: Optional[str] = None

    def open(self, sid: str) -> None:
        self.close()
        listener = self.listen(sid)
        try:
            self.selector.register(listener, selectors.EVENT_READ, "save-accept")
        except Exception:
            listener.close()
            raise
        self.listener = listener
        self.sid = sid

    def close(self) -> None:
        """Detach every connection before the next game can use the gate."""
        for conn in list(self.clients):
            self._drop(conn)
        if self.listener is not None:
            self._drop(self.listener)
        self.listener = None
        self.sid = None

    def _drop(self, conn: socket.socket) -> None:
        self.clients.pop(conn, None)
        try:
            self.selector.unregister(conn)
        except (KeyError, ValueError):
            pass
        conn.close()

    def accept(self) -> None:
        if self.listener is None:
            return
        try:
            conn, _ = self.listener.accept()
        except OSError:
            return
        if len(self.clients) >= SAVE_CLIENTS_MAX:
            # Evict the oldest silent client. A submitted save keeps its place.
            for held, client in self.clients.items():
                if not client.asked:
                    self._drop(held)
                    break
            else:
                conn.close()
                return
        try:
            conn.setblocking(False)
            self.selector.register(conn, selectors.EVENT_READ, "save-client")
        except Exception:
            conn.close()
            raise
        self.clients[conn] = _Client(LineReader(self.line_limit), time.monotonic() + self.request_timeout)

    def expire(self) -> None:
        now = time.monotonic()
        for conn, client in list(self.clients.items()):
            if not client.asked and now > client.deadline:
                self._drop(conn)

    def _reply(self, conn: socket.socket, message: Message) -> None:
        if conn not in self.clients:
            return
        try:
            conn.sendall(encode_line(message))
        except (OSError, ValueError):  # ValueError: a line no reader would take (encode_line)
            pass
        finally:
            self._drop(conn)

    def read(self, conn: socket.socket) -> None:
        client = self.clients.get(conn)
        if client is None or self.sid is None:
            return
        try:
            data = conn.recv(65536)
            requests = client.reader.feed(data) if data and not client.asked else []
        except FrameTooLarge as too_long:
            if too_long.messages and not client.asked:
                # A whole request, and then a line that is not one: the
                # request stands, as it would had it come in a read of its own.
                client.asked = True
                self._dispatch(conn, too_long.messages[0])
                return
            self._reply(
                conn,
                {
                    "type": "saved",
                    "ok": False,
                    "error": {"code": "save_too_large", "message": "La partida supera el tamaño permitido"},
                },
            )
            return
        except OSError:
            self._drop(conn)
            return
        if not data:
            self._drop(conn)
        elif requests:
            client.asked = True
            self._dispatch(conn, requests[0])

    def _dispatch(self, conn: socket.socket, request: Message) -> None:
        if self.sid is None:
            return
        if not self.dispatch(self.sid, request, lambda message: self._reply(conn, message)):
            self._reply(
                conn,
                {
                    "type": "saved",
                    "ok": False,
                    "error": {
                        "code": "save_failed",
                        "message": "El lanzador no pudo atender el guardado",
                    },
                },
            )
