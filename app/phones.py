"""Registro de celulares conectados por sala: una cola de long-poll por (room_id, token)."""

from __future__ import annotations

import queue
import threading

_lock = threading.Lock()
_rooms: dict[str, dict[str, queue.Queue]] = {}


def register(room_id: str, token: str) -> queue.Queue:
    """Alta (o reemplazo) de la cola del celular ``token`` en ``room_id``."""
    q: queue.Queue = queue.Queue()
    with _lock:
        room = _rooms.setdefault(room_id, {})
        room[token] = q
    return q


def unregister(room_id: str, token: str, q: queue.Queue | None = None) -> None:
    """Baja del token en ``room_id``. Si se pasa ``q`` solo se borra si sigue siendo la suya."""
    with _lock:
        room = _rooms.get(room_id)
        if not room:
            return
        if q is None or room.get(token) is q:
            room.pop(token, None)
        if not room:
            _rooms.pop(room_id, None)


def push(room_id: str, cmd: dict) -> int:
    """Envía ``cmd`` a los celulares de ``room_id`` y devuelve cuántos lo recibieron."""
    with _lock:
        queues = list(_rooms.get(room_id, {}).values())
    for q in queues:
        q.put(cmd)
    return len(queues)
