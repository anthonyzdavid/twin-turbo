from __future__ import annotations

import os
from collections.abc import AsyncIterator
from typing import Any, Dict

import httpx


class OllamaClient:
    def __init__(self) -> None:
        host = os.getenv("OLLAMA_HOST", "127.0.0.1:11434")
        if not host.startswith(("http://", "https://")):
            host = f"http://{host}"
        self.base_url = host.rstrip("/")
        self.default_model = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
        self.timeout = httpx.Timeout(
            connect=float(os.getenv("OLLAMA_CONNECT_TIMEOUT", "10")),
            read=float(os.getenv("OLLAMA_READ_TIMEOUT", "300")),
            write=float(os.getenv("OLLAMA_WRITE_TIMEOUT", "30")),
            pool=float(os.getenv("OLLAMA_POOL_TIMEOUT", "10")),
        )

    async def request(self, path: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            response = await client.post(f"{self.base_url}{path}", json=payload)
            response.raise_for_status()
            return response.json()

    async def stream(self, path: str, payload: Dict[str, Any]) -> AsyncIterator[bytes]:
        async with httpx.AsyncClient(timeout=None) as client:
            async with client.stream("POST", f"{self.base_url}{path}", json=payload) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line:
                        yield f"{line}\n".encode("utf-8")

    async def tags(self) -> Dict[str, Any]:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(f"{self.base_url}/api/tags")
            response.raise_for_status()
            return response.json()

    async def health(self) -> bool:
        try:
            await self.tags()
            return True
        except httpx.HTTPError:
            return False
