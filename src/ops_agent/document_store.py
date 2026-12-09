"""Almacén efímero Redis REST para la demo documental."""

from __future__ import annotations

import asyncio
import json
import secrets
from dataclasses import dataclass
from time import time
from typing import Any

import httpx

from .config import DemoSettings
from .rag.index import Chunk


class DocumentStoreError(RuntimeError):
    """Error técnico al hablar con Redis."""


class DocumentUnavailableError(DocumentStoreError):
    """La preparación no existe, ha caducado o ya se consumió."""


class RateLimitedError(DocumentStoreError):
    def __init__(self, retry_after: int) -> None:
        super().__init__("rate limited")
        self.retry_after = retry_after


class DemoDisabledError(DocumentStoreError):
    pass


@dataclass(frozen=True)
class StoredDocument:
    chunks: list[Chunk]


@dataclass(frozen=True)
class RoomReservation:
    room_name: str
    identity: str


_PREPARE_SCRIPT = """
local enabled = redis.call('GET', KEYS[1])
if enabled ~= '1' then return {'disabled'} end
local ip_count = tonumber(redis.call('GET', KEYS[2]) or '0')
local total_count = tonumber(redis.call('GET', KEYS[3]) or '0')
if ip_count >= tonumber(ARGV[3])
   or total_count >= tonumber(ARGV[4]) then return {'rate', ARGV[5]} end
redis.call('SET', KEYS[4], ARGV[1], 'EX', ARGV[2], 'NX')
if redis.call('EXISTS', KEYS[4]) == 0 then return {'collision'} end
redis.call('INCR', KEYS[2]); redis.call('EXPIRE', KEYS[2], ARGV[6])
redis.call('INCR', KEYS[3]); redis.call('EXPIRE', KEYS[3], ARGV[6])
return {'ok'}
"""

_RESERVE_SCRIPT = """
if redis.call('GET', KEYS[1]) ~= '1' then return {'disabled'} end
if redis.call('EXISTS', KEYS[2]) == 0 then return {'missing'} end
local body = redis.call('GET', KEYS[2])
if tonumber(redis.call('GET', KEYS[3]) or '0') >= tonumber(ARGV[3])
   or tonumber(redis.call('GET', KEYS[4]) or '0') >= tonumber(ARGV[4])
   then return {'rate', ARGV[5]} end
if redis.call('SET', KEYS[5], body, 'EX', ARGV[1], 'NX') == false then return {'used'} end
redis.call('DEL', KEYS[2])
redis.call('INCR', KEYS[3]); redis.call('EXPIRE', KEYS[3], ARGV[6])
redis.call('INCR', KEYS[4]); redis.call('EXPIRE', KEYS[4], ARGV[6])
return {'ok'}
"""

_CLAIM_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 then return {'claimed'} end
local body = redis.call('GETDEL', KEYS[2])
if not body then return {'missing'} end
redis.call('SET', KEYS[1], '1', 'EX', ARGV[1])
return {'ok', body}
"""


class RedisDocumentStore:
    def __init__(self, settings: DemoSettings) -> None:
        self._settings = settings

    @property
    def ready(self) -> bool:
        return bool(
            self._settings.upstash_redis_rest_url and self._settings.upstash_redis_rest_token
        )

    async def _command(self, command: list[Any]) -> Any:
        if not self.ready:
            raise DemoDisabledError("Redis no está configurado")
        assert self._settings.upstash_redis_rest_url is not None
        assert self._settings.upstash_redis_rest_token is not None
        headers = {
            "Authorization": f"Bearer {self._settings.upstash_redis_rest_token.get_secret_value()}"
        }
        timeout = httpx.Timeout(3.0, connect=1.0)
        try:
            async with asyncio.timeout(4.0):
                async with httpx.AsyncClient(timeout=timeout) as client:
                    response = await client.post(
                        self._settings.upstash_redis_rest_url, json=command, headers=headers
                    )
                    response.raise_for_status()
                    payload = response.json()
        except (httpx.HTTPError, TimeoutError, ValueError) as exc:
            raise DocumentStoreError("Redis REST no está disponible") from exc
        if not isinstance(payload, dict) or payload.get("error"):
            raise DocumentStoreError("Redis rechazó la operación")
        return payload.get("result")

    def _key(self, suffix: str) -> str:
        return f"{self._settings.demo_redis_prefix}:{suffix}"

    async def prepare(self, chunks: list[Chunk], *, scope: str) -> str:
        document_id = secrets.token_hex(32)
        now = int(time())
        window = str(now // 3600)
        payload = json.dumps(
            {"v": 1, "chunks": [chunk.__dict__ for chunk in chunks]}, separators=(",", ":")
        )
        result = await self._command(
            [
                "EVAL",
                _PREPARE_SCRIPT,
                "4",
                self._key("control:enabled"),
                self._key(f"rate:documents:ip:{scope}:{window}"),
                self._key(f"rate:documents:total:{window}"),
                self._key(f"doc:{document_id}"),
                payload,
                "900",
                "10",
                "120",
                "3600",
                "3600",
            ]
        )
        if result and result[0] == "disabled":
            raise DemoDisabledError("demo desactivada")
        if result and result[0] == "rate":
            raise RateLimitedError(int(result[1]))
        if not result or result[0] != "ok":
            raise DocumentStoreError("No se pudo guardar la preparación")
        return document_id

    async def reserve(self, document_id: str, *, room_name: str, identity: str, scope: str) -> None:
        now = int(time())
        window = str(now // 3600)
        result = await self._command(
            [
                "EVAL",
                _RESERVE_SCRIPT,
                "5",
                self._key("control:enabled"),
                self._key(f"doc:{document_id}"),
                self._key(f"rate:calls:ip:{scope}:{window}"),
                self._key(f"rate:calls:total:{window}"),
                self._key(f"room:{room_name}"),
                "120",
                "3",
                "20",
                "3600",
                "3600",
            ]
        )
        if not result or result[0] != "ok":
            if result and result[0] in {"missing", "used"}:
                raise DocumentUnavailableError("preparación no disponible")
            if result and result[0] == "rate":
                raise RateLimitedError(int(result[1]))
            raise (
                DemoDisabledError("demo no disponible")
                if result and result[0] == "disabled"
                else DocumentStoreError("No se pudo reservar la sala")
            )

    async def consume(self, room_name: str) -> StoredDocument | None:
        result = await self._command(
            [
                "EVAL",
                _CLAIM_SCRIPT,
                "2",
                self._key(f"claim:{room_name}"),
                self._key(f"room:{room_name}"),
                "600",
            ]
        )
        if not result or result[0] != "ok":
            return None
        data = json.loads(result[1])
        chunks = [Chunk(**chunk) for chunk in data["chunks"]]
        return StoredDocument(chunks=chunks)


__all__ = [
    "DemoDisabledError",
    "DocumentStoreError",
    "DocumentUnavailableError",
    "RateLimitedError",
    "RedisDocumentStore",
    "StoredDocument",
]
