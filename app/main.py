from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse

from app.memory_store import MemoryStore
from app.ollama_client import OllamaClient
from app.schemas import (
    ApiResponse,
    ChatRequest,
    EmbedRequest,
    GenerateRequest,
    HarnessRequest,
    HarnessResponse,
    HarnessStepResult,
    MemoryDeleteResponse,
    MemoryListResponse,
    MemoryPutRequest,
    MemoryPutResponse,
    MemoryRecord,
)

app = FastAPI(
    title="Twin Turbo",
    description="Swarm-ready API wrapper for a local Ollama model with cached memory and harness runs.",
    version="0.3.0",
)
ollama = OllamaClient()
memory = MemoryStore()
default_num_ctx = int(os.getenv("OLLAMA_NUM_CTX_DEFAULT", "2048"))


def _model(model: Optional[str]) -> str:
    return model or ollama.default_model


def _http_error(error: httpx.HTTPStatusError) -> HTTPException:
    detail: Any
    try:
        detail = error.response.json()
    except ValueError:
        detail = error.response.text
    return HTTPException(status_code=error.response.status_code, detail=detail)


def _options_with_defaults(options: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    merged: Dict[str, Any] = {}
    if default_num_ctx > 0:
        merged["num_ctx"] = default_num_ctx
    if options:
        merged.update(options)
    return merged or None


def _chat_query(request: ChatRequest) -> str:
    if request.memory_query:
        return request.memory_query
    user_messages = [message.content for message in request.messages if message.role == "user"]
    return "\n".join(user_messages[-3:])


def _with_memory_for_generate(request: GenerateRequest, payload: Dict[str, Any]) -> Dict[str, Any]:
    if not request.use_memory or request.memory_limit <= 0:
        return {"keys": []}
    context = memory.context_block(
        query=request.memory_query or request.prompt,
        namespace=None,
        limit=request.memory_limit,
    )
    if context["text"]:
        payload["system"] = "\n\n".join(
            part for part in [request.system, context["text"]] if part
        )
    return {"keys": context["keys"]}


def _prompt_with_previous(prompt: str, previous_response: Optional[str]) -> str:
    if not previous_response:
        return prompt
    return "\n\n".join(
        [
            prompt,
            "Previous harness output:",
            previous_response,
        ]
    )


def _with_memory_for_chat(request: ChatRequest, payload: Dict[str, Any]) -> Dict[str, Any]:
    if not request.use_memory or request.memory_limit <= 0:
        return {"keys": []}
    context = memory.context_block(
        query=_chat_query(request),
        namespace=None,
        limit=request.memory_limit,
    )
    if context["text"]:
        payload["messages"] = [
            {"role": "system", "content": context["text"]},
        ] + payload["messages"]
    return {"keys": context["keys"]}


@app.get("/health")
async def health() -> Dict[str, Any]:
    ollama_ready = await ollama.health()
    return {
        "ok": ollama_ready,
        "service": "twin-turbo",
        "default_model": ollama.default_model,
        "default_num_ctx": default_num_ctx,
        "ollama_url": ollama.base_url,
        "memory_db": memory.path,
    }


@app.get("/models")
async def models() -> Dict[str, Any]:
    try:
        return await ollama.tags()
    except httpx.HTTPStatusError as error:
        raise _http_error(error) from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.put("/api/memory/{key}", response_model=MemoryPutResponse)
async def put_memory(key: str, request: MemoryPutRequest) -> MemoryPutResponse:
    item = memory.put(
        key=key,
        namespace=request.namespace,
        kind=request.kind,
        content=request.content,
        tags=request.tags,
        metadata=request.metadata,
    )
    return MemoryPutResponse(ok=True, item=MemoryRecord(**item))


@app.get("/api/memory/{key}", response_model=MemoryRecord)
async def get_memory(key: str) -> MemoryRecord:
    item = memory.get(key)
    if not item:
        raise HTTPException(status_code=404, detail="Memory item not found")
    return MemoryRecord(**item)


@app.get("/api/memory", response_model=MemoryListResponse)
async def list_memory(
    q: Optional[str] = None,
    namespace: Optional[str] = None,
    kind: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
) -> MemoryListResponse:
    items = memory.search(query=q, namespace=namespace, kind=kind, limit=limit)
    records = [MemoryRecord(**item) for item in items]
    return MemoryListResponse(count=len(records), items=records)


@app.delete("/api/memory/{key}", response_model=MemoryDeleteResponse)
async def delete_memory(key: str) -> MemoryDeleteResponse:
    deleted = memory.delete(key)
    return MemoryDeleteResponse(ok=True, deleted=deleted, key=key)


@app.post("/api/generate", response_model=ApiResponse)
async def generate(request: GenerateRequest) -> Any:
    model = _model(request.model)
    payload: Dict[str, Any] = {
        "model": model,
        "prompt": request.prompt,
        "stream": request.stream,
    }
    if request.system:
        payload["system"] = request.system
    options = _options_with_defaults(request.options)
    if options:
        payload["options"] = options
    memory_meta = _with_memory_for_generate(request, payload)

    if request.stream:
        return StreamingResponse(
            ollama.stream("/api/generate", payload),
            media_type="application/x-ndjson",
        )

    try:
        raw = await ollama.request("/api/generate", payload)
        raw["twin_turbo"] = {"memory_keys": memory_meta["keys"]}
        return ApiResponse(model=model, response=raw.get("response"), raw=raw)
    except httpx.HTTPStatusError as error:
        raise _http_error(error) from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.post("/api/chat", response_model=ApiResponse)
async def chat(request: ChatRequest) -> Any:
    model = _model(request.model)
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [message.model_dump() for message in request.messages],
        "stream": request.stream,
    }
    options = _options_with_defaults(request.options)
    if options:
        payload["options"] = options
    memory_meta = _with_memory_for_chat(request, payload)

    if request.stream:
        return StreamingResponse(
            ollama.stream("/api/chat", payload),
            media_type="application/x-ndjson",
        )

    try:
        raw = await ollama.request("/api/chat", payload)
        raw["twin_turbo"] = {"memory_keys": memory_meta["keys"]}
        message = raw.get("message", {})
        return ApiResponse(model=model, response=message.get("content"), raw=raw)
    except httpx.HTTPStatusError as error:
        raise _http_error(error) from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.post("/api/embed", response_model=ApiResponse)
async def embed(request: EmbedRequest) -> ApiResponse:
    model = _model(request.model)
    payload = {"model": model, "input": request.input}

    try:
        raw = await ollama.request("/api/embed", payload)
        return ApiResponse(model=model, response=raw.get("embeddings"), raw=raw)
    except httpx.HTTPStatusError as error:
        raise _http_error(error) from error
    except httpx.HTTPError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@app.post("/api/harness", response_model=HarnessResponse)
async def harness(request: HarnessRequest) -> HarnessResponse:
    model = _model(request.model)
    results = []
    previous_response: Optional[str] = None

    for iteration in range(1, request.iterations + 1):
        for step_index, step in enumerate(request.steps, start=1):
            prompt = _prompt_with_previous(
                step.prompt,
                previous_response if request.carry_forward else None,
            )
            generate_request = GenerateRequest(
                prompt=prompt,
                model=model,
                system=step.system,
                stream=False,
                options=step.options,
                use_memory=step.use_memory,
                memory_query=step.memory_query,
                memory_limit=step.memory_limit,
            )
            payload: Dict[str, Any] = {
                "model": model,
                "prompt": generate_request.prompt,
                "stream": False,
            }
            if generate_request.system:
                payload["system"] = generate_request.system
            options = _options_with_defaults(generate_request.options)
            if options:
                payload["options"] = options

            memory_meta = _with_memory_for_generate(generate_request, payload)
            started = time.perf_counter()
            try:
                raw = await ollama.request("/api/generate", payload)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                response_text = raw.get("response")
                previous_response = response_text or previous_response
                results.append(
                    HarnessStepResult(
                        iteration=iteration,
                        step=step_index,
                        prompt=prompt,
                        response=response_text,
                        memory_keys=memory_meta["keys"],
                        elapsed_ms=elapsed_ms,
                    )
                )
            except httpx.HTTPStatusError as error:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                if request.stop_on_error:
                    raise _http_error(error) from error
                results.append(
                    HarnessStepResult(
                        iteration=iteration,
                        step=step_index,
                        prompt=prompt,
                        memory_keys=memory_meta["keys"],
                        elapsed_ms=elapsed_ms,
                        error=str(error),
                    )
                )
            except httpx.HTTPError as error:
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                if request.stop_on_error:
                    raise HTTPException(status_code=503, detail=str(error)) from error
                results.append(
                    HarnessStepResult(
                        iteration=iteration,
                        step=step_index,
                        prompt=prompt,
                        memory_keys=memory_meta["keys"],
                        elapsed_ms=elapsed_ms,
                        error=str(error),
                    )
                )

    return HarnessResponse(
        model=model,
        iterations=request.iterations,
        carry_forward=request.carry_forward,
        results=results,
    )
