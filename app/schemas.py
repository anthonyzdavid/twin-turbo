from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field


class Message(BaseModel):
    role: Literal["system", "user", "assistant", "tool"]
    content: str = Field(..., min_length=1)


class GenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1)
    model: Optional[str] = None
    system: Optional[str] = None
    stream: bool = False
    options: Optional[Dict[str, Any]] = None
    use_memory: bool = True
    memory_query: Optional[str] = None
    memory_limit: int = Field(8, ge=0, le=25)


class ChatRequest(BaseModel):
    messages: List[Message] = Field(..., min_length=1)
    model: Optional[str] = None
    stream: bool = False
    options: Optional[Dict[str, Any]] = None
    use_memory: bool = True
    memory_query: Optional[str] = None
    memory_limit: int = Field(8, ge=0, le=25)


class EmbedRequest(BaseModel):
    input: Union[str, List[str]] = Field(..., min_length=1)
    model: Optional[str] = None


class HarnessStep(BaseModel):
    prompt: str = Field(..., min_length=1)
    system: Optional[str] = None
    options: Optional[Dict[str, Any]] = None
    use_memory: bool = True
    memory_query: Optional[str] = None
    memory_limit: int = Field(8, ge=0, le=25)


class HarnessRequest(BaseModel):
    steps: List[HarnessStep] = Field(..., min_length=1, max_length=25)
    model: Optional[str] = None
    iterations: int = Field(1, ge=1, le=10)
    carry_forward: bool = True
    stop_on_error: bool = True


class ApiResponse(BaseModel):
    model: str
    response: Any
    raw: Dict[str, Any]


class MemoryPutRequest(BaseModel):
    content: str = Field(..., min_length=1)
    kind: Literal["skill", "preference", "fact", "harness", "instruction", "other"] = "other"
    namespace: str = Field("default", min_length=1, max_length=80)
    tags: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MemoryRecord(BaseModel):
    key: str
    namespace: str
    kind: str
    content: str
    tags: List[str]
    metadata: Dict[str, Any]
    created_at: str
    updated_at: str


class MemoryListResponse(BaseModel):
    count: int
    items: List[MemoryRecord]


class MemoryPutResponse(BaseModel):
    ok: bool
    item: MemoryRecord


class MemoryDeleteResponse(BaseModel):
    ok: bool
    deleted: bool
    key: str


class HarnessStepResult(BaseModel):
    iteration: int
    step: int
    prompt: str
    response: Optional[str] = None
    memory_keys: List[str] = Field(default_factory=list)
    elapsed_ms: int
    error: Optional[str] = None


class HarnessResponse(BaseModel):
    model: str
    iterations: int
    carry_forward: bool
    results: List[HarnessStepResult]
