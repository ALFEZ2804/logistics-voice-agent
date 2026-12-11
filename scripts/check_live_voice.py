"""Prueba optativa de llamada real con un PDF ficticio y una pregunta WAV."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import wave
from collections.abc import Callable
from pathlib import Path
from statistics import median
from time import perf_counter
from uuid import uuid4

import httpx
from livekit import rtc


async def check(
    base_url: str, pdf_path: Path, wav_path: Path, title: str, turns: int, language: str
) -> None:
    doc_id = str(uuid4())
    pdf = await asyncio.to_thread(pdf_path.read_bytes)
    # La biblioteca exige sesión de invitado también en local: pasa el access token
    # de una cuenta invitada en LIBRARY_ACCESS_TOKEN (nunca lo imprimas).
    token = os.environ.get("LIBRARY_ACCESS_TOKEN")
    if not token:
        raise SystemExit("Falta LIBRARY_ACCESS_TOKEN (cuenta invitada) en el entorno.")
    headers = {"Authorization": f"Bearer {token}"}
    async with httpx.AsyncClient(
        base_url=base_url, timeout=30, trust_env=False, headers=headers
    ) as client:
        reserve = await client.post(
            "/api/documents",
            json={
                "id": doc_id,
                "title": title,
                "size_bytes": len(pdf),
            },
        )
        reserve.raise_for_status()
        try:
            await run_call(
                client, reserve.json()["upload"]["path"], pdf, doc_id, wav_path, turns, language
            )
        finally:
            await client.delete(f"/api/documents/{doc_id}")


async def run_call(
    client: httpx.AsyncClient,
    upload_path: str,
    pdf: bytes,
    doc_id: str,
    wav_path: Path,
    turns: int,
    language: str,
) -> None:
    uploaded = await client.post(
        upload_path,
        content=pdf,
        headers={
            "Content-Type": "application/pdf",
        },
    )
    uploaded.raise_for_status()
    assert uploaded.json()["status"] == "ready"
    print("PDF listo", flush=True)
    response = await client.post(
        "/api/calls",
        json={
            "source": "library",
            "document_ids": [doc_id],
            "mode": "ask",
            "language": language,
        },
    )
    response.raise_for_status()
    call = response.json()
    room = rtc.Room()
    subscribed = asyncio.Event()
    heard = asyncio.Event()
    heard_at = 0.0
    citations: asyncio.Queue[dict[str, object]] = asyncio.Queue()
    tasks: set[asyncio.Task[None]] = set()

    async def read_audio(track: rtc.Track) -> None:
        nonlocal heard_at
        stream = rtc.AudioStream(track)
        try:
            async for event in stream:
                if not heard.is_set() and any(abs(sample) > 400 for sample in event.frame.data):
                    heard_at = perf_counter()
                    heard.set()
        finally:
            await stream.aclose()

    @room.on("track_subscribed")
    def on_track(
        track: rtc.Track,
        publication: rtc.RemoteTrackPublication,
        participant: rtc.RemoteParticipant,
    ) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            task = asyncio.create_task(read_audio(track))
            tasks.add(task)
            task.add_done_callback(tasks.discard)
            subscribed.set()

    async def read_citations(reader: rtc.TextStreamReader, identity: str) -> None:
        result = json.loads(await reader.read_all())
        if result.get("v") == 1:
            await citations.put(result)

    def on_citations(reader: rtc.TextStreamReader, identity: str) -> None:
        task = asyncio.create_task(read_citations(reader, identity))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    room.register_text_stream_handler("documents.citations.v1", on_citations)
    audio_source = rtc.AudioSource(16000, 1)
    try:
        async with asyncio.timeout(235):
            await room.connect(call["url"], call["token"])
            track = rtc.LocalAudioTrack.create_audio_track("microphone", audio_source)
            await room.local_participant.publish_track(
                track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
            )
            print("Sala conectada", flush=True)
            await asyncio.wait_for(subscribed.wait(), timeout=25)
            await asyncio.wait_for(heard.wait(), timeout=15)
            print("Saludo de voz recibido", flush=True)
            await asyncio.sleep(3)
            delays = []
            for turn in range(turns):
                started = await play_question(audio_source, wav_path, heard.clear)
                await asyncio.wait_for(heard.wait(), timeout=40)
                delay = round((heard_at - started) * 1000)
                result = await asyncio.wait_for(citations.get(), timeout=20)
                cited = result["citations"]
                pages = (
                    [item["page"] for item in cited if item["document_id"] == doc_id]
                    if isinstance(cited, list)
                    else []
                )
                print(f"Turno {turn + 1}: audio a {delay} ms, páginas citadas {pages}", flush=True)
                if 2 not in pages:
                    raise AssertionError("El turno no citó la página 2 del PDF subido.")
                delays.append(delay)
                await asyncio.sleep(0.5)
            print(
                f"Turnos verificados: {turns}. Mediana {median(delays):.0f} ms, "
                f"máximo {max(delays)} ms.",
                flush=True,
            )
    finally:
        await room.disconnect()
        await audio_source.aclose()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def play_question(
    source: rtc.AudioSource, path: Path, on_speech_end: Callable[[], None]
) -> float:
    with wave.open(str(path), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2)
        pcm = wav.readframes(wav.getnframes())
    for offset in range(0, len(pcm), 640):
        frame = pcm[offset : offset + 640].ljust(640, b"\x00")
        await source.capture_frame(rtc.AudioFrame(frame, 16000, 1, 320))
        await asyncio.sleep(0.02)
    start = perf_counter()
    on_speech_end()
    for _ in range(40):
        await source.capture_frame(rtc.AudioFrame(bytes(640), 16000, 1, 320))
        await asyncio.sleep(0.02)
    return start


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("wav", type=Path, help="Pregunta PCM16 mono 16 kHz")
    parser.add_argument("--url", default="http://127.0.0.1:8010")
    parser.add_argument("--title", default="Expense reimbursement test")
    parser.add_argument("--language", choices=("es", "en"), default="en")
    parser.add_argument("--turns", type=int, choices=range(1, 11), default=1)
    args = parser.parse_args()
    try:
        asyncio.run(check(args.url, args.pdf, args.wav, args.title, args.turns, args.language))
    except httpx.HTTPStatusError as exc:
        raise SystemExit(f"HTTP {exc.response.status_code} en {exc.request.url.path}") from None
    except Exception as exc:
        # Los errores del SDK pueden incluir datos de señalización. Solo mostramos el tipo.
        raise SystemExit(f"Prueba interrumpida: {type(exc).__name__}") from None


if __name__ == "__main__":
    main()
