"""Adaptador asíncrono de Auth, Data API y Storage."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from pydantic import ValidationError

from .config import DocumentSettings
from .models import CallClaim, CallRequest, DocumentError, DocumentReservation, EvidenceChunk
from .sample_corpus import SAMPLE_TITLES, sample_manifest

BUCKET = "voice-documents"
_FIELDS = "id,title,status,error_code,created_at,expires_at"
_ERRORS = {
    "document_not_found": (404, "No se encuentra el documento."),
    "reservation_conflict": (409, "La reserva tiene otros datos."),
    "library_full": (409, "La biblioteca admite hasta 20 PDFs."),
    "upload_missing": (409, "El archivo subido aún no está disponible."),
    "size_mismatch": (409, "El tamaño del archivo no coincide con la reserva."),
    "retry_unavailable": (409, "El documento no admite un reintento."),
    "documents_not_ready": (409, "No hay documentos listos en la selección."),
    "sample_unavailable": (503, "El ejemplo todavía no está disponible."),
    "sample_has_changed": (409, "El PDF ha cambiado. Versiona el corpus antes de actualizarlo."),
    "rate_limited": (429, "Se ha alcanzado el límite temporal de uso."),
    "unauthorized": (401, "El espacio ha caducado o ha sido eliminado."),
}


def _unavailable() -> DocumentError:
    return DocumentError("library_unavailable", "La biblioteca no está disponible ahora.", 503)


class SupabaseLibrary:
    def __init__(self, settings: DocumentSettings, client: httpx.AsyncClient) -> None:
        self._settings = settings
        self._client = client

    def _url(self, path: str) -> str:
        if not self._settings.supabase_url:
            raise _unavailable()
        return self._settings.supabase_url.rstrip("/") + path

    def _headers(self) -> dict[str, str]:
        if self._settings.supabase_secret_key is None:
            raise _unavailable()
        key = self._settings.supabase_secret_key.get_secret_value()
        # Las claves opacas van solo en apikey. Las legacy son JWT.
        headers = {"apikey": key}
        if key.count(".") == 2:
            headers["Authorization"] = f"Bearer {key}"
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str] | None = None,
        allowed: tuple[int, ...] = (),
        **options: Any,
    ) -> httpx.Response:
        try:
            async with asyncio.timeout(15):
                result = await self._client.request(
                    method,
                    self._url(path),
                    headers={**self._headers(), **(headers or {})},
                    **options,
                )
        except (httpx.HTTPError, TimeoutError) as exc:
            raise _unavailable() from exc
        if not result.is_success and result.status_code not in allowed:
            raise _unavailable()
        return result

    async def authenticate(self, bearer: str | None) -> UUID:
        if bearer is None or not bearer.startswith("Bearer ") or len(bearer) > 8192:
            raise DocumentError("unauthorized", "Necesitas iniciar sesión.", 401)
        key = self._settings.supabase_publishable_key
        if not key:
            raise _unavailable()
        result = await self._request(
            "GET",
            "/auth/v1/user",
            headers={"apikey": key, "Authorization": bearer},
            allowed=(400, 401, 403, 404),
        )
        if not result.is_success:
            raise DocumentError("unauthorized", "La sesión ya no es válida.", 401)
        try:
            return UUID(result.json()["id"])
        except (KeyError, ValueError, TypeError) as exc:
            raise _unavailable() from exc

    async def rpc(self, name: str, **params: Any) -> Any:
        response = await self._request("POST", f"/rest/v1/rpc/{name}", json=params)
        try:
            result = response.json()
        except ValueError as exc:
            raise _unavailable() from exc
        if isinstance(result, dict) and "error" in result:
            code = result["error"]
            status, message = _ERRORS.get(code, (503, "La operación no está disponible."))
            raise DocumentError(code, message, status, retry_after=result.get("retry_after"))
        return result

    async def _rows(self, **filters: str) -> list[dict[str, Any]]:
        response = await self._request("GET", "/rest/v1/documents", params=filters)
        try:
            rows = response.json()
        except ValueError as exc:
            raise _unavailable() from exc
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise _unavailable()
        return rows

    async def _owned(self, owner: UUID, doc_id: UUID, fields: str) -> dict[str, Any]:
        rows = await self._rows(
            id=f"eq.{doc_id}",
            owner_id=f"eq.{owner}",
            select=fields,
            status="neq.deleting",
            **{"or": "(expires_at.is.null,expires_at.gt.now)"},
        )
        if not rows:
            raise DocumentError("document_not_found", "No se encuentra el documento.", 404)
        return rows[0]

    async def list_documents(self, owner: UUID) -> list[dict[str, Any]]:
        return await self._rows(
            owner_id=f"eq.{owner}",
            select=_FIELDS,
            status="neq.deleting",
            order="created_at.desc,id.asc",
            **{"or": "(expires_at.is.null,expires_at.gt.now)"},
        )

    async def get_document(self, owner: UUID, doc_id: UUID) -> dict[str, Any]:
        return await self._owned(owner, doc_id, _FIELDS)

    async def sample(self) -> dict[str, object]:
        rows = await self._rows(
            select="sample_key", status="eq.ready", sample_key=f"in.({','.join(SAMPLE_TITLES)})"
        )
        if {row["sample_key"] for row in rows} != set(SAMPLE_TITLES):
            raise DocumentError("sample_unavailable", "El ejemplo todavía no está disponible.", 503)
        return sample_manifest()

    async def reserve(self, owner: UUID, item: DocumentReservation) -> dict[str, object]:
        row = await self.rpc(
            "reserve_document",
            p_id=str(item.id),
            p_owner=str(owner),
            p_title=item.title,
            p_size=item.size_bytes,
        )
        result = {"id": row["id"], "status": row["status"]}
        if row["status"] == "awaiting_upload":
            path = row["storage_path"]
            response = await self._request(
                "POST",
                f"/storage/v1/object/upload/sign/{BUCKET}/{quote(path)}",
                headers={"x-upsert": "false"},
                json={},
            )
            # Storage expone el token como parámetro de la URL firmada.
            from urllib.parse import parse_qs, urlsplit

            try:
                token = parse_qs(urlsplit(response.json()["url"]).query)["token"][0]
            except (TypeError, ValueError, KeyError) as exc:
                raise _unavailable() from exc
            result["upload"] = {"path": path, "token": token}
        return result

    async def complete(self, owner: UUID, doc_id: UUID, *, uploads_enabled: bool) -> Any:
        row = await self._owned(owner, doc_id, "id,status,storage_path")
        object_size = None
        if row["status"] == "awaiting_upload":
            if not uploads_enabled:
                raise DocumentError("uploads_disabled", "Las subidas están desactivadas.", 503)
            response = await self._request(
                "GET",
                f"/storage/v1/object/info/{BUCKET}/{quote(row['storage_path'])}",
                allowed=(404, 400),
            )
            if response.is_success:
                metadata = response.json()
                object_size = metadata.get("size", (metadata.get("metadata") or {}).get("size"))
                if type(object_size) is not int:
                    raise _unavailable()
            elif response.status_code != 404 and str(response.json().get("statusCode")) != "404":
                raise _unavailable()
        return await self.change(owner, doc_id, "complete", size=object_size)

    async def change(
        self, owner: UUID, doc_id: UUID, action: str, *, size: int | None = None
    ) -> Any:
        return await self.rpc(
            "change_document", p_id=str(doc_id), p_owner=str(owner), p_action=action, p_size=size
        )

    async def sign_file(self, owner: UUID, doc_id: UUID) -> str:
        row = await self._owned(owner, doc_id, "status,storage_path,expires_at")
        ttl = (
            min(
                60,
                int(
                    (datetime.fromisoformat(row["expires_at"]) - datetime.now(UTC)).total_seconds()
                ),
            )
            if row["expires_at"]
            else 0
        )
        if row["status"] != "ready" or ttl < 1:
            raise DocumentError("document_not_found", "No se encuentra el documento listo.", 404)
        result = await self._request(
            "POST",
            f"/storage/v1/object/sign/{BUCKET}/{quote(row['storage_path'])}",
            json={"expiresIn": ttl},
        )
        path = result.json().get("signedURL")
        if not isinstance(path, str) or not path.startswith("/object/sign/"):
            raise _unavailable()
        return self._url("/storage/v1" + path)

    async def create_call(
        self, owner: UUID | None, request: CallRequest, room_name: str, identity: str, scope: str
    ) -> UUID:
        call_id = uuid4()
        await self.rpc(
            "reserve_call",
            p_id=str(call_id),
            p_owner=str(owner) if owner else None,
            p_source=request.source,
            p_ids=([str(item) for item in request.document_ids] if request.document_ids else None),
            p_mode=request.mode,
            p_language=request.language,
            p_room=room_name,
            p_identity=identity,
            p_scope=scope,
            p_sample_keys=list(SAMPLE_TITLES),
        )
        return call_id

    async def claim(self, room_name: str, call_id: UUID) -> CallClaim | None:
        rows = await self.rpc("claim_call", p_room=room_name, p_id=str(call_id))
        return CallClaim.model_validate(rows[0]) if rows else None

    async def search(
        self, room: str, call_id: UUID, query: str, vector: list[float] | None
    ) -> list[EvidenceChunk]:
        rows = await self.rpc(
            "search_call_chunks",
            p_room=room,
            p_id=str(call_id),
            p_query=query,
            p_embedding=json.dumps(vector) if vector else None,
        )
        try:
            return [EvidenceChunk.model_validate(row) for row in rows]
        except (ValidationError, TypeError) as exc:
            raise _unavailable() from exc

    async def overview(self, room: str, call_id: UUID) -> list[EvidenceChunk]:
        rows = await self.rpc("call_document_catalog", p_id=str(call_id), p_room=room)
        try:
            return [EvidenceChunk.model_validate(row) for row in rows]
        except (ValidationError, TypeError) as exc:
            raise _unavailable() from exc

    async def search_document(
        self, room: str, call_id: UUID, document_id: UUID, query: str, page: int | None
    ) -> list[EvidenceChunk]:
        rows = await self.rpc(
            "call_document_matches",
            p_id=str(call_id),
            p_room=room,
            p_document=str(document_id),
            p_query=query,
            p_page=page,
        )
        try:
            return [EvidenceChunk.model_validate(row) for row in rows]
        except (ValidationError, TypeError) as exc:
            raise _unavailable() from exc

    async def download(self, path: str, limit: int) -> bytes:
        try:
            async with (
                asyncio.timeout(20),
                self._client.stream(
                    "GET",
                    self._url(f"/storage/v1/object/{BUCKET}/{quote(path)}"),
                    headers=self._headers(),
                ) as response,
            ):
                response.raise_for_status()
                data = bytearray()
                async for chunk in response.aiter_bytes(65536):
                    if len(data) + len(chunk) > limit:
                        raise DocumentError(
                            "document_too_large", "El PDF supera el tamaño permitido.", 422
                        )
                    data.extend(chunk)
                return bytes(data)
        except (httpx.HTTPError, TimeoutError) as exc:
            raise _unavailable() from exc

    async def put_sample(self, path: str, pdf: bytes) -> None:
        response = await self._request(
            "POST",
            f"/storage/v1/object/{BUCKET}/{quote(path)}",
            content=pdf,
            headers={"content-type": "application/pdf", "x-upsert": "false"},
            allowed=(409, 400),
        )
        if response.is_success:
            return
        if response.status_code != 409 and str(response.json().get("statusCode")) != "409":
            raise _unavailable()
        if await self.download(path, len(pdf)) != pdf:
            raise DocumentError(
                "sample_has_changed", "Versiona el corpus antes de actualizarlo.", 409
            )

    async def remove(self, doc_id: str, path: str) -> None:
        await self._request("DELETE", f"/storage/v1/object/{BUCKET}", json={"prefixes": [path]})
        await self._request(
            "DELETE", "/rest/v1/documents", params={"id": f"eq.{doc_id}", "status": "eq.deleting"}
        )
